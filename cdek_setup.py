"""Owner-only CDEK access check. No shipments, payments or buyer data."""
import asyncio
import base64
import hmac
import json
import math
import os
from pathlib import Path
import re
import tempfile

import aiohttp
from aiohttp import web
from cryptography.fernet import Fernet, InvalidToken

import cdek
import database


def path():
    return Path(database.DB_PATH).resolve().with_name(".kroog-cdek.enc")


def vault():
    secret = os.environ.get("KROOG_WEB_SECRET", "").encode()
    if len(secret) < 32:
        raise web.HTTPServiceUnavailable()
    key = hmac.digest(secret, b"kroog/cdek/account/v1", "sha256")
    return Fernet(base64.urlsafe_b64encode(key))


def credentials(data):
    keys = {}
    for field in ("client_id", "client_secret"):
        value = data.get(field)
        if not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,512}", value.strip()):
            raise web.HTTPBadRequest(text="Проверьте оба поля из раздела «Интеграция» СДЭК.")
        keys[field] = value.strip()
    return keys


def read():
    try:
        return credentials(json.loads(vault().decrypt(path().read_bytes())))
    except (OSError, InvalidToken, ValueError, AttributeError, web.HTTPBadRequest):
        raise web.HTTPConflict(text="Не удалось прочитать ключи. Введите их заново.") from None


def save(keys):
    target = path()
    encrypted = vault().encrypt(json.dumps(credentials(keys)).encode())
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        try:
            tmp.write(encrypted)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, target)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


async def preview(keys):
    # Internet shop (1), Moscow to Saint Petersburg, one estimated box.
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=7)) as session:
            async with session.post(cdek.API + "oauth/token", allow_redirects=False,
                                    data=dict(grant_type="client_credentials", **keys)) as response:
                if response.status in (400, 401, 403):
                    raise web.HTTPConflict(text="СДЭК отклонил ключи. Проверьте идентификатор и пароль интеграции.")
                if response.status != 200:
                    raise ValueError()
                auth = await response.json(content_type=None)
                token = auth.get("access_token") if isinstance(auth, dict) else None
                if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,8192}", token):
                    raise ValueError()
            sample = {"type": 1, "from_location": {"code": 44},
                      "to_location": {"code": 137}, "packages": cdek.boxes(1)}
            async with session.post(cdek.API + "calculator/tarifflist", allow_redirects=False,
                                    headers={"Authorization": "Bearer " + token}, json=sample) as response:
                if response.status != 200:
                    raise web.HTTPConflict(text="СДЭК принял ключи, но не вернул расчёт. Повторите проверку позже.")
                data = await response.json(content_type=None)
        costs = []
        for tariff in data.get("tariff_codes") or []:
            if not isinstance(tariff, dict) or tariff.get("delivery_mode") != 4:
                continue
            try:
                price = float(tariff["delivery_sum"])
            except (TypeError, ValueError, OverflowError, KeyError):
                continue
            if math.isfinite(price) and 0 < price < 1_000_000:
                costs.append(price)
        if not costs:
            raise web.HTTPConflict(text="СДЭК принял ключи, но не вернул тарифов от пункта до пункта для интернет-магазина.")
        return min(costs)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, TypeError, AttributeError):
        raise web.HTTPConflict(text="Нет ответа для проверки СДЭК. Повторите позже.") from None


async def setup(request):
    import shop
    shop.admin(request)
    data = await shop.payload(request)
    op = data.get("op")
    if op == "status":
        return web.json_response({"saved": path().is_file()})
    if op not in ("check", "connect", "disconnect"):
        raise web.HTTPBadRequest()
    shop.limit_requests(shop.identity(request)["id"], "cdek-setup", 6)
    from contextlib import closing
    import cdek_shipping
    if op == "disconnect":
        with closing(database.get_connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            cdek_shipping.change_account(db)
            path().unlink(missing_ok=True)
        return web.json_response({"saved": False})
    previous = path().stat().st_ino if path().is_file() else None
    keys = credentials(data) if op == "connect" else read()
    price = await preview(keys)
    if previous != (path().stat().st_ino if path().is_file() else None):
        raise web.HTTPConflict(text="Настройки изменились. Откройте раздел СДЭК заново.")
    if op == "connect":
        with closing(database.get_connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            cdek_shipping.change_account(db, keys)
            save(keys)
    return web.json_response({"saved": True, "verified": True, "price": price})
