"""Private, invitation-scoped review uploads. The feed only needs small JPEGs."""
import asyncio
import io
import os
import re
import shutil
import subprocess
import uuid
from contextlib import closing
from pathlib import Path

from aiohttp import web
from PIL import Image, ImageOps

import artwork
import database

MB = 1024**2
TOTAL = 100 * MB
PHOTO = 25 * MB
COUNT = 6
KEY = re.compile("[0-9a-f]{32}")
processing = asyncio.Semaphore(1)


def setup(db):
    columns = {row[1] for row in db.execute("PRAGMA table_info(review_photos)")}
    for name, declaration in (("filename", "TEXT"), ("kind", "TEXT NOT NULL DEFAULT 'photo'")):
        if name not in columns:
            db.execute(f"ALTER TABLE review_photos ADD COLUMN {name} {declaration}")


def root():
    return Path(database.DB_PATH).resolve().parent / "review-media"


def stage(ref):
    return root() / ".staging" / str(int(ref))


def discard(ref):
    shutil.rmtree(stage(ref), ignore_errors=True)


def remove(db, ref):
    for (name,) in db.execute("SELECT filename FROM review_photos WHERE order_id=? AND filename IS NOT NULL", (ref,)):
        (root()/name).unlink(missing_ok=True)
    db.execute("DELETE FROM review_photos WHERE order_id=?", (ref,))
    db.execute("DELETE FROM review_replies WHERE order_id=?", (ref,))
    discard(ref)


def cleanup(db, now):
    # Also collect unreferenced files after a stopped/rolled-back submission.
    directory = root()
    if not directory.is_dir():
        return
    for folder in (directory/".staging").glob("*"):
        if folder.name.isdigit() and folder.stat().st_mtime < now - 7200:
            discard(folder.name)
    keep = {r[0] for r in db.execute("SELECT filename FROM review_photos WHERE filename IS NOT NULL")}
    for f in directory.iterdir():
        if f.is_file() and f.name not in keep and f.stat().st_mtime < now - 7200:
            f.unlink(missing_ok=True)


def thumbnail(source):
    with Image.open(source, formats=["JPEG"]) as image:
        image.thumbnail((256,256))
        result = io.BytesIO()
        image.save(result, "JPEG", quality=86)
        return result.getvalue()


def photo(source, output):
    with Image.open(source, formats=["JPEG","PNG","WEBP"]) as image:
        if image.width*image.height > 50_000_000 or max(image.size) > 16000:
            raise web.HTTPBadRequest(text="Выберите фото до 50 мегапикселей.")
        ImageOps.exif_transpose(image, in_place=True)
        if image.mode != "RGB":
            image = image.convert("RGB")
        image.save(output, "JPEG", quality=94, subsampling=0)
    return thumbnail(output)


def ffmpeg():
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
        return get_ffmpeg_exe()
    except ImportError:
        return "ffmpeg"


def video(source, output):
    # Only local MOV/MP4 and WebM files, no playlists, network or external references.
    with source.open("rb") as stream:
        head = stream.read(12)
    if head[4:8] == b"ftyp":
        fmt = "mov"
    elif head[:4] == b"\x1aE\xdf\xa3":
        fmt = "matroska"
    else:
        raise ValueError()
    command = [ffmpeg(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
               "-max_alloc", str(128*MB), "-protocol_whitelist", "file",
               "-threads", "2", "-f", fmt, "-i", str(source), "-map", "0:V:0"]
    # Decode a frame ourselves. Never trust a client-supplied thumbnail.
    poster = subprocess.run(command + ["-frames:v", "1", "-vf",
        "scale=256:256:force_original_aspect_ratio=decrease,setsar=1",
        "-threads","1","-c:v","mjpeg","-f","image2pipe","pipe:1"],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20).stdout
    thumb = thumbnail(io.BytesIO(poster))
    # Keep H.264 frames intact. Convert phone HEVC and WebM at their native resolution.
    info = subprocess.run([command[0],"-nostdin","-hide_banner","-protocol_whitelist","file",
                           "-f",fmt,"-i",str(source)],stderr=subprocess.PIPE,timeout=10).stderr
    copy = re.search(rb"Video: (\w+)", info)
    codec = ["-c:v","copy"] if copy and copy[1]==b"h264" and fmt=="mov" else [
        "-c:v","libx264","-preset","veryfast","-crf","20","-pix_fmt","yuv420p",
        "-vf","pad=ceil(iw/2)*2:ceil(ih/2)*2","-threads","2"]
    subprocess.run(command + ["-map","0:a:0?","-map_metadata","-1","-map_chapters","-1",
        *codec,"-c:a","aac","-ac","2","-b:a","160k","-movflags","+faststart",
        "-fs",str(2*TOTAL),"-f","mp4",str(output)], check=True, stderr=subprocess.DEVNULL, timeout=125)
    if output.stat().st_size>=2*TOTAL-2*MB:
        raise ValueError()
    return thumb


def prepare(source, kind):
    target = source.with_suffix(".mp4" if kind=="video" else ".jpg")
    # Work on a private hard link, even if a different tab replaces the selection.
    link = source.with_name(uuid.uuid4().hex+".source")
    temp = link.with_suffix(".out")
    try:
        os.link(source, link)
        thumb = (video if kind=="video" else photo)(link, temp)
        if not source.exists() or not source.samefile(link):
            raise web.HTTPConflict(text="Вложения изменились. Отправьте отзыв ещё раз.")
        source.with_suffix(".thumb").write_bytes(thumb)
        temp.replace(target)
    except (ValueError, SyntaxError, OSError, Image.DecompressionBombError, subprocess.SubprocessError):
        message = ("Не удалось обработать видео. Попробуйте короткое видео MP4, MOV или WebM."
                   if kind=="video" else "Не удалось открыть фото. Попробуйте JPEG, PNG или WebP.")
        raise web.HTTPBadRequest(text=message)
    finally:
        link.unlink(missing_ok=True)
        temp.unlink(missing_ok=True)


def keys(values):
    if (not isinstance(values, list) or len(values)>COUNT or
            not all(isinstance(v,str) and KEY.fullmatch(v) for v in values) or len(set(values))!=len(values)):
        raise web.HTTPBadRequest(text="Можно добавить до 6 фото и видео.")
    return values


async def upload(request, review_order):
    h = request.headers
    key, kind = h.get("X-Upload-Id"), h.get("X-Upload-Kind")
    selection = keys(h.get("X-Review-Files","").split(","))
    try:
        size, offset = int(h["X-Upload-Size"]), int(h["X-Upload-Offset"])
    except (KeyError, ValueError):
        raise web.HTTPBadRequest()
    chunk = await request.read()
    end = offset+len(chunk)
    if (key not in selection or kind not in ("photo","video") or
            not 0 <= offset < end <= size <= TOTAL or len(chunk)>artwork.MAX_CHUNK):
        raise web.HTTPBadRequest(text="Проверьте вложения. Общий размер — до 100 МБ.")
    if kind=="photo" and size>PHOTO:
        raise web.HTTPBadRequest(text="Размер одного фото — до 25 МБ.")
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = review_order(db,request)
        if row["state"]!="invited":
            raise web.HTTPConflict(text="Отзыв уже отправлен.")
        folder = stage(row["id"])
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        os.utime(folder)
        for f in folder.iterdir():
            if f.stem not in selection and f.suffix in (".photo",".video",".jpg",".mp4",".thumb"):
                f.unlink(missing_ok=True)
        src = folder/(key+"."+kind)
        if src.with_suffix(".photo" if kind=="video" else ".video").exists():
            raise web.HTTPBadRequest()
        used = sum(f.stat().st_size for f in folder.iterdir()
                   if f.suffix in (".photo",".video") and f!=src)
        if used+size>TOTAL:
            raise web.HTTPBadRequest(text="Общий размер фото и видео — до 100 МБ.")
        artwork.check_space(folder, size*2)
        current = src.stat().st_size if src.exists() else 0
        if current == offset:
            with src.open("ab") as out:
                out.write(chunk)
        elif current >= end:
            with src.open("rb") as old:
                old.seek(offset)
                if old.read(len(chunk))!=chunk:
                    raise web.HTTPConflict(text="Выберите вложение заново.")
        else:
            raise web.HTTPConflict(text="Загрузка прервалась. Отправьте отзыв ещё раз.")
        if end==size and src.stat().st_size!=size:
            raise web.HTTPConflict()
    if end==size:
        async with processing:
            if not src.with_suffix(".mp4" if kind=="video" else ".jpg").exists():
                await asyncio.to_thread(prepare, src, kind)
    return web.json_response({"received":end})


def attach(db, ref, values):
    folder = stage(ref)
    selected = []
    for key in keys(values):
        src = folder/(key+".mp4")
        if not src.is_file():
            src = folder/(key+".jpg")
        if not src.is_file() or not src.with_suffix(".thumb").is_file():
            raise web.HTTPBadRequest(text="Загрузите вложения ещё раз.")
        selected.append(src)
    for src in selected:
        name = uuid.uuid4().hex+src.suffix
        os.link(src, root()/name)
        db.execute("INSERT INTO review_photos(order_id,image,filename,kind) VALUES(?,?,?,?)",
                   (ref,src.with_suffix(".thumb").read_bytes(),name,"video" if src.suffix==".mp4" else "photo"))
