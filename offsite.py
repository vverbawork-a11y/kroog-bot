"""Daily, independent Yandex Object Storage replica of a verified .kroog file.

Only an authenticated owner can connect a dedicated bucket. The service never
changes bucket policy, removes objects or sends the key for opening a snapshot.
"""
from __future__ import annotations

import asyncio
import base64
from contextlib import closing
import hmac
import json
import logging
import os
from pathlib import Path
import re
import tempfile
import time

from aiohttp import web
from cryptography.fernet import Fernet

import recovery

PREFIX = "kroog/"
ENDPOINT = "https://storage.yandexcloud.net"
_TASK = None
_error = ""
_retry_at = 0
_last_request = 0


class SetupError(Exception):
    """Safe operator-facing message, never include SDK output or user input."""


def path():
    # Outside both the archive and any served directories.
    return recovery.base().parent / ".kroog-offsite.enc"


def vault():
    secret = os.environ.get("KROOG_WEB_SECRET", "").encode()
    if len(secret) < 32:
        raise SetupError("Не задан ключ резервного копирования.")
    key = hmac.digest(secret, b"kroog/offsite/yandex/v1", "sha256")
    return Fernet(base64.urlsafe_b64encode(key))


def save(config):
    data = vault().encrypt(json.dumps(config).encode())
    dest = path()
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.replace(temp, dest)
        finally:
            temp.unlink(missing_ok=True)


def read():
    source = path()
    if source.is_symlink():
        raise SetupError("Проверьте файл настроек облака.")
    try:
        sealed = source.read_bytes()
    except FileNotFoundError:
        return None
    return json.loads(vault().decrypt(sealed))


def credentials(data):
    fields = {}
    for name, pattern in (("bucket", r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]"),
                          ("access", r"[A-Za-z0-9_-]{12,128}"),
                          ("secret", r"[A-Za-z0-9_.+/=-]{16,256}")):
        value = data.get(name)
        if not isinstance(value, str) or not re.fullmatch(pattern, value.strip()):
            raise web.HTTPBadRequest(text="Проверьте имя бакета и обе части статического ключа.")
        fields[name] = value.strip()
    return fields


def client(config):
    from boto3.session import Session
    from botocore.config import Config
    options = Config(signature_version="s3v4", s3={"addressing_style":"path"},
                     connect_timeout=6, read_timeout=90, retries={"total_max_attempts":3},
                     request_checksum_calculation="when_required",
                     response_checksum_validation="when_required")
    return Session().client("s3", endpoint_url=ENDPOINT, region_name="ru-central1",
                            aws_access_key_id=config["access"],
                            aws_secret_access_key=config["secret"], config=options)


def check_expiry(rules):
    """Require exactly one active seven-day rule scoped to all of kroog/."""
    active = [r for r in rules if r.get("Status") == "Enabled"]
    if len(active) != 1:
        raise SetupError("Для kroog/ нужно одно активное правило удаления через 7 дней. "
                         f"Активных правил в бакете — {len(active)}.")
    rule = active[0]
    expiry = rule.get("Expiration", {})
    if expiry.get("Days") != 7 or "Date" in expiry or expiry.get("ExpiredObjectDeleteMarker"):
        raise SetupError("Выберите удаление текущих объектов через 7 дней с момента загрузки.")
    if rule.get("Transitions"):
        raise SetupError("Уберите смену класса хранения из правила для kroog/.")

    # S3 supports legacy Prefix, Filter.Prefix and Filter.And.Prefix.
    # Never treat an empty scope or a tag/size restriction as equivalent.
    if "Filter" in rule and "Prefix" in rule:
        raise SetupError("Задайте префикс kroog/ только в одном фильтре.")
    scope = rule.get("Filter", {"Prefix": rule.get("Prefix")})
    if set(scope) == {"And"}:
        scope = scope["And"]
        if scope.get("Tags") == []:
            scope = {k: v for k, v in scope.items() if k != "Tags"}
    if set(scope) - {"Prefix"}:
        raise SetupError("Оставьте только префикс kroog/ без фильтров по размеру и меткам.")
    if not scope.get("Prefix"):
        raise SetupError("В правиле нет префикса. Ограничьте удаление папкой kroog/.")
    if scope["Prefix"] != PREFIX:
        raise SetupError("Проверьте префикс правила. Нужен ровно kroog/ со слешем на конце.")


def check_bucket(s3, bucket):
    acl = s3.get_bucket_acl(Bucket=bucket)
    if any(g["Grantee"].get("Type") == "Group" or g["Grantee"].get("URI")
           for g in acl["Grants"]):
        raise SetupError("Уберите групповой доступ к бакету. Нужен отдельный закрытый бакет.")
    if s3.get_bucket_versioning(Bucket=bucket).get("Status"):
        raise SetupError("Выберите отдельный бакет без версионирования.")
    check_expiry(s3.get_bucket_lifecycle_configuration(Bucket=bucket).get("Rules", []))


def preflight(config):
    with closing(client(config)) as s3:
        check_bucket(s3, config["bucket"])


def send(s3, bucket, archive):
    from boto3.s3.transfer import TransferConfig
    # Use the SDK's multipart implementation even for multi-GB orders.
    transfer = TransferConfig(multipart_threshold=64*recovery.MB,
                              multipart_chunksize=32*recovery.MB, use_threads=False)
    s3.upload_file(str(archive), bucket, PREFIX+archive.name, Config=transfer,
                   ExtraArgs={"ContentType":"application/octet-stream", "StorageClass":"STANDARD"})


def replicate(config, archive, upload=send):
    if archive.is_symlink() or not recovery.NAME.fullmatch(archive.name):
        raise ValueError("Archive expected")
    bucket = config["bucket"]
    with closing(client(config)) as s3:
        check_bucket(s3, bucket)
        size = archive.stat().st_size
        expected = recovery.digest(archive)
        upload(s3, bucket, archive)
        result = s3.get_object(Bucket=bucket, Key=PREFIX+archive.name)
        with closing(result["Body"]) as stream:
            if result["ContentLength"] != size or recovery.hash_stream(stream) != expected:
                raise SetupError("Облако вернуло неполный или изменённый архив. Локальная копия сохранена.")
    # Advance the checkpoint only after reading back the entire object.
    save(dict(config, name=archive.name, size=size, stamp=int(recovery.NAME.fullmatch(archive.name)[2]),
              verified=int(time.time())))


def busy():
    return bool(_TASK and not _TASK.done())


def status():
    result = {"busy":busy(), "connected":False, "error":_error, "healthy":False}
    try:
        config = read()
    except Exception:
        result["error"] = "Не удалось открыть настройки облака. Подключите бакет заново."
        return result
    if config:
        result.update({k:config[k] for k in ("bucket","stamp","size","verified","name")})
        result.update(connected=True, healthy=not _error and 0 <= time.time()-config["stamp"] < 31*3600)
    return result


async def copy(config, archive=None):
    global _error, _retry_at
    try:
        if archive is None:
            # First connection and explicit retries take a current snapshot,
            # never an old version that might lack the latest delivery settings.
            await asyncio.to_thread(preflight, config)
            archive = await recovery.run(manual=True)
            if not archive:
                raise SetupError("Не удалось создать проверенную локальную копию.")
        elif not await recovery.run(verify=archive):
            raise SetupError("Не удалось проверить локальную копию. Облако не обновлено.")
        await asyncio.to_thread(replicate, config, archive)
        _error = ""
        _retry_at = 0
        return
    except SetupError as exc:
        _error = str(exc)
    except Exception as exc:
        logging.warning("Offsite copy failed (%s)", type(exc).__name__)
        code = getattr(exc,"response",{}).get("Error",{}).get("Code")
        _error = {
            "NoSuchLifecycleConfiguration":"Включите правило удаления через 7 дней для kroog/.",
            "NoSuchBucket":"Бакет не найден. Проверьте его имя.",
            "AccessDenied":"Проверьте права на бакет, чтение настроек и загрузку объектов.",
            "InvalidAccessKeyId":"Проверьте идентификатор статического ключа.",
            "SignatureDoesNotMatch":"Проверьте секретную часть статического ключа.",
        }.get(code,"Выгрузка не подтверждена. Проверьте доступ к Яндекс Облаку и лимит бакета.")
    _retry_at = time.time()+3600


def tick():
    """Called by the local scheduler after its own snapshot work; never block it."""
    global _TASK
    now = time.time()
    if busy() or now < _retry_at:
        return
    config = read()
    if not config:
        return
    # First verified automatic snapshot of each Moscow day. The last
    # uploaded snapshot survives restarts, including a delayed retry.
    midnight = (int(now) + 10800) // recovery.DAY * recovery.DAY - 10800
    if config["stamp"] >= midnight:
        return
    for stamp, archive in recovery.archives(recovery.base()):
        if archive.name.startswith("auto-"):
            if (0 <= now-stamp < recovery.INTERVAL+1800 and
                    stamp >= midnight):
                _TASK = asyncio.create_task(copy(config,archive))
            break


def request(op, data):
    global _TASK, _error, _retry_at, _last_request
    if busy():
        raise web.HTTPConflict(text="Дождитесь окончания выгрузки.")
    if op == "cloud-off":
        path().unlink(missing_ok=True)
        _error = ""
        _retry_at = _last_request = 0
        return
    if _last_request and time.monotonic()-_last_request < 60:
        raise web.HTTPTooManyRequests(text="Повторите через минуту.")
    try:
        config = credentials(data) if op == "cloud-connect" else read()
    except web.HTTPException:
        raise
    except Exception:
        raise web.HTTPBadRequest(text="Подключите бакет заново.") from None
    if not config:
        raise web.HTTPBadRequest(text="Сначала подключите Яндекс Облако.")
    _last_request = time.monotonic()
    _TASK = asyncio.create_task(copy(config))
