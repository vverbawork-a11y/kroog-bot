"""Private artwork uploads for Mini App orders.

Artwork is stored beside the persistent SQLite DB, never in public static routes.
Only the Telegram-authenticated manager can download it.
"""
from contextlib import closing
import math
import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

from aiohttp import web
# TinyTag 2.1.2 (MIT) ships with the release for offline VPS updates.
from vendor_tinytag import TinyTag, TinyTagException

import database

FIELDS = {"sleeve_front", "sleeve_back", "label_a", "label_b"}
EXTENSIONS = {".jpg", ".jpeg", ".png", ".pdf", ".tif", ".tiff", ".psd", ".ai"}
AUDIO_FIELDS = {f"audio_{side}_{n:02}" for side in "ab" for n in range(1, 31)}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".ogg", ".aif", ".aiff", ".flac"}
MAX_TOTAL = 80 * 1024 * 1024
MAX_FILE = 20 * 1024 * 1024
MAX_PAYLOAD = 16384
# Staged orders may also list four designs and up to 60 Unicode track names.
MAX_MANIFEST = 48 * 1024
MAX_CHUNK = 768 * 1024
UPLOAD_TTL = 30 * 60
MAX_PENDING_UPLOADS = 32


def validate_signature(path, suffix):
    # Reject renamed scripts/executables. This is format screening, not antivirus.
    with path.open("rb") as source:
        head = source.read(1024)
    if suffix in AUDIO_EXTENSIONS:
        if ((suffix == ".wav" and head[:4] in (b"RIFF", b"RF64") and head[8:12] == b"WAVE")
                or (suffix in (".aif", ".aiff") and head[:4] == b"FORM" and head[8:12] in (b"AIFF", b"AIFC"))
                or (suffix == ".flac" and head.startswith(b"fLaC"))
                or (suffix == ".ogg" and head.startswith(b"OggS\x00") and len(head) > 27
                    and head[26] and head[27 + head[26]:].startswith((b"\x01vorbis", b"OpusHead")))
                or (suffix == ".mp3" and (head.startswith(b"ID3") or
                    (len(head) >= 4 and head[0] == 255 and head[1] & 0xE6 == 0xE2)))):
            return
        raise web.HTTPBadRequest(text="Содержимое трека не соответствует формату файла.")
    signatures = {
        ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",),
        ".png": (b"\x89PNG\r\n\x1a\n",),
        ".tif": (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"),
        ".tiff": (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"),
        ".psd": (b"8BPS\x00\x01",), ".pdf": (b"%PDF-",),
        ".ai": (b"%PDF-", b"%!PS-Adobe-"),
    }
    if not head.startswith(signatures.get(suffix, ())):
        raise web.HTTPBadRequest(text="Содержимое макета не соответствует формату файла.")


def measure_sides(files, stage, limit_minutes, data):
    """Measure direct uploads independently of the durations reported by the phone."""
    measured = {}
    for side in "ab":
        paths = [stage / entry["stored"] for key, entry in files.items()
                 if key.startswith(f"audio_{side}_")]
        if not paths:
            continue
        gap = data.get("gap_" + side, 2)
        if type(gap) not in (int, float) or not 0 <= gap <= 15:
            raise web.HTTPBadRequest(text="Проверьте паузы между треками.")
        seconds = gap * (len(paths) - 1)
        for path in paths:
            try:
                duration = TinyTag.get(path, tags=False).duration
            except (TinyTagException, OSError, ValueError, OverflowError):
                duration = None
            if not duration or not math.isfinite(duration) or duration <= 0:
                raise web.HTTPBadRequest(text=f"Не удалось прочитать трек на стороне {side.upper()}.")
            seconds += duration
        length = math.ceil(seconds - 1e-7)
        if length > limit_minutes * 60:
            raise web.HTTPBadRequest(text=f"На стороне {side.upper()} больше {limit_minutes} минут. Уберите один из треков.")
        measured["duration_" + side] = f"{length // 60}:{length % 60:02}"
    return measured


async def bounded_read(stream, limit=MAX_PAYLOAD):
    body = bytearray()
    while True:
        chunk = await stream.read_chunk(size=8192)
        if not chunk:
            return bytes(body)
        body.extend(chunk)
        if len(body) > limit:
            raise web.HTTPRequestEntityTooLarge(max_size=limit, actual_size=len(body))



def directory():
    root = Path(database.DB_PATH).resolve().parent / "uploads"
    root.mkdir(parents=True, exist_ok=True)
    return root


def discard(stage):
    if stage:
        shutil.rmtree(stage, ignore_errors=True)


def file_info(key, original, mime):
    if key not in FIELDS | AUDIO_FIELDS or not isinstance(original, str) or not isinstance(mime, str):
        raise web.HTTPBadRequest(text="Неизвестный файл заказа.")
    original = re.sub(r"[\x00-\x1f\x7f]", "_", original.replace("\\", "/").split("/")[-1])
    suffix = Path(original).suffix.lower()
    if key in AUDIO_FIELDS:
        if suffix not in AUDIO_EXTENSIONS or mime.lower().startswith("video/"):
            raise web.HTTPBadRequest(text="Поддерживаются MP3, WAV, FLAC, AIFF и OGG.")
    elif suffix not in EXTENSIONS:
        raise web.HTTPBadRequest(text="Поддерживаются JPG, PNG, PDF, TIFF, PSD и AI.")
    if len(original) > 150:
        original = original[:150-len(suffix)] + suffix
    return original, key + suffix, suffix


def check_size(key, size, total):
    if total > MAX_TOTAL:
        raise web.HTTPRequestEntityTooLarge(max_size=MAX_TOTAL, actual_size=total,
            text="Макеты и треки вместе должны занимать до 80 МБ.")
    if key in FIELDS and size > MAX_FILE:
        raise web.HTTPRequestEntityTooLarge(max_size=MAX_FILE, actual_size=size,
            text="Каждый макет должен быть не больше 20 МБ.")


def incoming(owner, token):
    # Never use a client-supplied filename or account id in the filesystem.
    if type(owner) is not int or not isinstance(token, str) or not re.fullmatch("[0-9a-f]{32}", token):
        raise web.HTTPBadRequest(text="Некорректный номер загрузки.")
    return directory() / f".incoming-{owner}-{token}"


def expire_uploads(now):
    # Caller holds the same SQLite write lock as append and claim.
    for folder in directory().glob(".incoming-*"):
        if folder.stat().st_mtime <= now - UPLOAD_TTL:
            discard(folder)


def append_chunk(owner, headers, body):
    key = headers.get("X-Upload-Field")
    offset = headers.get("X-Upload-Offset", "")
    if key not in FIELDS | AUDIO_FIELDS or not re.fullmatch("[0-9]{1,8}", offset) or not body:
        raise web.HTTPBadRequest(text="Неверная часть файла.")
    if len(body) > MAX_CHUNK:
        raise web.HTTPRequestEntityTooLarge(max_size=MAX_CHUNK, actual_size=len(body))
    offset = int(offset)
    folder = incoming(owner, headers.get("X-Upload-Id"))
    path = folder / key
    check_size(key, offset + len(body), offset + len(body))
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if not folder.exists():
            if offset or headers.get("X-Upload-Start") != "1":
                raise web.HTTPConflict(text="Загрузка прервалась. Отправьте заказ ещё раз.")
            expire_uploads(time.time())
            for old in folder.parent.glob(f".incoming-{owner}-*"):
                discard(old)
            if sum(1 for _ in folder.parent.glob(".incoming-*")) >= MAX_PENDING_UPLOADS:
                raise web.HTTPServiceUnavailable(text="Повторите загрузку позже.")
            folder.mkdir(mode=0o700)
        size = path.stat().st_size if path.exists() else 0
        if offset != size:
            # A lost response may cause the browser to retry the same bytes.
            if size == offset + len(body):
                with path.open("rb") as source:
                    source.seek(offset)
                    if source.read() == body:
                        return size
            raise web.HTTPConflict(text="Нарушена последовательность загрузки. Отправьте заказ ещё раз.")
        check_size(key, size + len(body), sum(f.stat().st_size for f in folder.iterdir()) + len(body))
        if shutil.disk_usage(folder).free < MAX_TOTAL + len(body):
            raise web.HTTPServiceUnavailable(text="Повторите загрузку позже.")
        with path.open("ab") as output:
            output.write(body)
        os.utime(folder)
        return offset + len(body)


def claim_upload(owner, upload):
    if not isinstance(upload, dict) or not isinstance(upload.get("files"), dict) or not upload["files"]:
        raise web.HTTPBadRequest(text="Проверьте список файлов.")
    folder = incoming(owner, upload.get("id"))
    entries = upload["files"]
    files, total = {}, 0
    stage = Path(tempfile.mkdtemp(prefix=".pending-", dir=directory()))
    try:
        with closing(database.get_connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if (not folder.is_dir() or folder.stat().st_mtime <= time.time() - UPLOAD_TTL or
                    {p.name for p in folder.iterdir()} != set(entries)):
                raise web.HTTPConflict(text="Файлы загружены не полностью. Отправьте заказ ещё раз.")
            os.replace(folder, stage)
        for key, entry in entries.items():
            if not isinstance(entry, dict):
                raise web.HTTPBadRequest(text="Проверьте данные файла.")
            original, name, suffix = file_info(key, entry.get("name"), entry.get("type", ""))
            path = stage / key
            size = path.stat().st_size
            if not size or type(entry.get("size")) is not int or size != entry["size"]:
                raise web.HTTPConflict(text="Файл загружен не полностью. Отправьте заказ ещё раз.")
            total += size
            check_size(key, size, total)
            validate_signature(path, suffix)
            path.rename(stage / name)
            files[key] = {"name": original, "stored": name, "size": size}
        return files, stage
    except BaseException:
        discard(stage)
        raise


async def receive(request, owner=None):
    """Return (JSON payload, files manifest, temporary upload dir).

    A JSON-only order remains supported for older clients.
    """
    # Browsers encode FormData with only a text field as urlencoded rather
    # than multipart. Orders without uploaded artwork must also work.
    if request.content_type == "application/x-www-form-urlencoded":
        try:
            form = await request.post()
            if len(form) != 1 or "payload" not in form:
                raise ValueError
            data = json.loads(form["payload"])
            if not isinstance(data, dict):
                raise ValueError
            return data, {}, None
        except (ValueError, TypeError, KeyError):
            raise web.HTTPBadRequest(text="Некорректная заявка.")

    if request.content_type != "multipart/form-data":
        try:
            data = await request.json()
        except (ValueError, TypeError):
            raise web.HTTPBadRequest(text="Не удалось прочитать заявку.")
        if not isinstance(data, dict):
            raise web.HTTPBadRequest(text="Некорректная заявка.")
        body_size = request.get("body_size", 0)
        if body_size > MAX_PAYLOAD:
            order = {k: v for k, v in data.items() if k != "upload"}
            if "upload" not in data or len(json.dumps(order).encode()) > MAX_PAYLOAD:
                raise web.HTTPRequestEntityTooLarge(max_size=MAX_PAYLOAD, actual_size=body_size)
        if "upload" in data:
            files, stage = claim_upload(owner, data.pop("upload"))
            return data, files, stage
        return data, {}, None

    stage = Path(tempfile.mkdtemp(prefix=".pending-", dir=directory()))
    files = {}
    total = 0
    data = None
    try:
        reader = await request.multipart()
        async for part in reader:
            if part.name == "payload" and part.filename is None:
                if data is not None:
                    raise web.HTTPBadRequest(text="Повторяющиеся параметры заказа.")
                body = await bounded_read(part)
                try:
                    data = json.loads(body.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    raise web.HTTPBadRequest(text="Некорректная заявка.")
            elif (part.name in FIELDS or part.name in AUDIO_FIELDS) and part.filename:
                key = part.name
                if key in files:
                    raise web.HTTPBadRequest(text="Файл для этой стороны уже прикреплён.")
                original, name, suffix = file_info(key, part.filename, part.headers.get("Content-Type", ""))
                size = 0
                with (stage / name).open("wb") as output:
                    while chunk := await part.read_chunk(size=65536):
                        size += len(chunk)
                        total += len(chunk)
                        check_size(key, size, total)
                        output.write(chunk)
                if not size:
                    raise web.HTTPBadRequest(text="Прикреплён пустой файл.")
                validate_signature(stage / name, suffix)
                files[key] = {"name": original, "stored": name, "size": size}
            else:
                raise web.HTTPBadRequest(text="Неизвестное поле в заявке.")
        if not isinstance(data, dict):
            raise web.HTTPBadRequest(text="Отсутствуют параметры заказа.")
        return data, files, stage
    except BaseException:
        discard(stage)
        raise


def finalize(stage, order_id, files):
    """Move staged files to an order-owned directory before DB commit."""
    if not stage:
        return None
    if not files:
        discard(stage)
        return None
    target = directory() / str(order_id)
    if target.exists():
        raise RuntimeError("Order artwork directory already exists")
    os.replace(stage, target)
    return target


def stored_file(order_id, manifest, field):
    if (field not in FIELDS and field not in AUDIO_FIELDS) or not isinstance(manifest, dict):
        raise web.HTTPNotFound(text="Макет не найден.")
    entry = manifest.get(field)
    if not isinstance(entry, dict) or entry.get("stored") not in {
        # Keep previously accepted M4A files downloadable for existing orders.
        field + ext for ext in (AUDIO_EXTENSIONS | {".m4a"} if field in AUDIO_FIELDS else EXTENSIONS)
    }:
        raise web.HTTPNotFound(text="Макет не найден.")
    result = directory() / str(order_id) / entry["stored"]
    if not result.is_file():
        raise web.HTTPNotFound(text="Файл макета не найден.")
    return result, entry.get("name", field)
