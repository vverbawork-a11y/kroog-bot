"""Private credentials for Russian Post. Only the manager can check acceptance offices."""
import asyncio
import base64
import hmac
import json
import os
import re
import tempfile
from pathlib import Path

import aiohttp
from aiohttp import web
from cryptography.fernet import Fernet, InvalidToken

import database

URL = "https://otpravka-api.pochta.ru/1.0/user-shipping-points"


def path():
    return Path(database.DB_PATH).resolve().with_name(".kroog-postal.enc")


def vault():
    secret = os.environ.get("KROOG_WEB_SECRET", "").encode()
    if len(secret) < 32:
        raise web.HTTPServiceUnavailable()
    return Fernet(base64.urlsafe_b64encode(hmac.digest(secret,b"kroog/postal/account/v1","sha256")))


def save(data):
    target = path()
    encrypted = vault().encrypt(json.dumps(data).encode())
    with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as f:
        try:
            f.write(encrypted)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name,target)
        finally:
            Path(f.name).unlink(missing_ok=True)


def read():
    try:
        return json.loads(vault().decrypt(path().read_bytes()))
    except (OSError,ValueError,InvalidToken):
        raise web.HTTPConflict(text="Не удалось прочитать подключение. Введите данные заново.") from None


def credentials(data):
    token,key=data.get("token"),data.get("key")
    if not isinstance(token,str) or not isinstance(key,str):
        raise web.HTTPBadRequest(text="Заполните оба поля.")
    token=token.strip().removeprefix("AccessToken ").strip()
    key=key.strip().removeprefix("Basic ").strip()
    if not re.fullmatch(r"[!-~]{8,512}",token) or not re.fullmatch(r"[A-Za-z0-9+/]{4,4096}={0,2}",key):
        raise web.HTTPBadRequest(text="Проверьте токен и ключ из нижнего поля генератора Почты.")
    return {"token":token,"key":key}


async def offices(keys):
    headers={"Authorization":"AccessToken "+keys["token"],"X-User-Authorization":"Basic "+keys["key"],
             "Content-Type":"application/json;charset=UTF-8","Accept":"application/json"}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as client:
            async with client.get(URL,headers=headers,allow_redirects=False) as r:
                if r.status in (401,403):
                    raise web.HTTPConflict(text="Почта отклонила доступ. Проверьте токен приложения и ключ пользователя.")
                if r.status==429:
                    raise web.HTTPConflict(text="Лимит запросов Почты исчерпан. Повторите позже.")
                if r.status!=200:
                    raise web.HTTPConflict(text=f"Почта не подтвердила подключение (HTTP {r.status}).")
                rows=await r.json(content_type=None)
        if not isinstance(rows,list):
            raise ValueError()
        active=sorted({str(row["operator-postcode"]) for row in rows if isinstance(row,dict)
                       and row.get("enabled",True) is True and re.fullmatch(r"[1-9]\d{5}",str(row.get("operator-postcode","")))})
        if not active:
            raise web.HTTPConflict(text="В ответе Почты нет доступных отделений сдачи. Проверьте настройки сервиса.")
        return active
    except (TimeoutError,aiohttp.ClientError,ValueError,TypeError):
        raise web.HTTPConflict(text="Нет ответа со списком отделений Почты. Повторите проверку позже.") from None


async def setup(request):
    import shop
    shop.admin(request)
    data=await shop.payload(request)
    op=data.get("op")
    if op=="status":
        return web.json_response({"saved":path().is_file(),"offices":read()["offices"] if path().is_file() else []})
    if op not in ("check","connect","disconnect"):
        raise web.HTTPBadRequest()
    shop.limit_requests(shop.identity(request)["id"],"postal-setup",6)
    if op=="disconnect":
        path().unlink(missing_ok=True)
        return web.json_response({"saved":False,"offices":[]})
    previous=path().stat().st_ino if path().is_file() else None
    keys=credentials(data) if op=="connect" else read()
    points=await offices(keys)
    if previous!=(path().stat().st_ino if path().is_file() else None):
        raise web.HTTPConflict(text="Подключение изменилось. Откройте настройки заново.")
    save(dict(keys,offices=points))
    return web.json_response({"saved":True,"offices":points,"verified":True})
