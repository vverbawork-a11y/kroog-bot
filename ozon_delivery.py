"""Owner-only Ozon Delivery setup. No buyer data, shipments or money movement."""
import asyncio
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import tempfile
from uuid import UUID

import aiohttp
from aiohttp import web
from yarl import URL
import database

TOKEN = URL("https://xapi.ozon.ru/oauth/token")
SCOPES = ["delivery-api.delivery", "delivery-api.delivery-point", "delivery-api.order"]


def vault():
    from cryptography.fernet import Fernet
    secret = os.environ.get("KROOG_WEB_SECRET", "").encode()
    if len(secret) < 32:
        raise web.HTTPServiceUnavailable()
    key = hmac.digest(secret, b"kroog/ozon-delivery/private-app/v1", hashlib.sha256)
    return Fernet(base64.urlsafe_b64encode(key))


def path():
    return Path(database.DB_PATH).resolve().with_name(".kroog-ozon.enc")


def save(keys):
    target = path()
    data = vault().encrypt(json.dumps(keys).encode())
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, target)
        finally:
            Path(f.name).unlink(missing_ok=True)


def read():
    from cryptography.fernet import InvalidToken
    try:
        return json.loads(vault().decrypt(path().read_bytes()))
    except (InvalidToken, OSError, ValueError):
        raise web.HTTPConflict(text="Введите ключи приложения заново.") from None


async def authorize(keys):
    payload = dict(keys, grant_type="client_credentials", scope=SCOPES)
    try:
        async with asyncio.timeout(12), aiohttp.ClientSession() as session:
            url = TOKEN
            for _ in range(4):
                async with session.post(url, json=payload, allow_redirects=False) as r:
                    if r.status in (301,302,303,307,308):
                        url = url.join(URL(r.headers["Location"]))
                        if url.origin()!=TOKEN.origin() or url.user or url.password or url.path!=TOKEN.path:
                            raise ValueError()
                        continue
                    if r.status in (400,401,403):
                        raise web.HTTPConflict(text="Ozon не подтвердил доступ. Проверьте ключи и права приложения.")
                    if r.status != 200:
                        raise ValueError()
                    data = await r.json(content_type=None)
                    if not isinstance(data,dict) or not data.get("access_token"):
                        raise ValueError()
                    scopes = data.get("scope",[])
                    if isinstance(scopes,str):
                        scopes=scopes.split()
                    if not isinstance(scopes,list) or not all(k in scopes for k in SCOPES):
                        raise web.HTTPConflict(text="Проверьте права на доставку, пункты выдачи и заказы.")
                    return data["access_token"]
    except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError):
        pass
    raise web.HTTPBadGateway()


async def setup_app(request):
    import shop
    if not request.get("web_manager"):
        raise web.HTTPNotFound()
    shop.admin(request)
    data = await shop.payload(request)
    op = data.get("op")
    if op == "status":
        return web.json_response({"saved":path().is_file()})
    shop.limit_requests(shop.identity(request)["id"], "ozon-setup", 6)
    if op == "disconnect":
        path().unlink(missing_ok=True)
        return web.json_response({"saved":False})
    if op == "connect":
        cid, secret = data.get("client_id"), data.get("client_secret")
        if not (isinstance(cid,str) and isinstance(secret,str) and 1<=len(secret)<=2048):
            raise web.HTTPBadRequest(text="Нужны оба ключа приложения.")
        try:
            keys = dict(client_id=str(UUID(cid)),client_secret=secret)
        except ValueError:
            raise web.HTTPBadRequest(text="Проверьте Client ID приложения Ozon Доставки.")
    elif op == "check":
        keys = read()
    else:
        raise web.HTTPBadRequest()
    await authorize(keys)
    if op == "connect":
        save(keys)
    return web.json_response({"saved":True, "verified":True})
