"""Narrow, owner-authorised adapter for the unofficial lknpd web interface.

There is deliberately no generic proxy or password login. The SMS challenge is
ephemeral. The refresh credential stays outside the shop database and backups.
"""
import asyncio
import base64
from datetime import datetime
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import time

import aiohttp
from aiohttp import web
from cryptography.fernet import Fernet, InvalidToken

import config
import database
from finance import MSK

BASE = "https://lknpd.nalog.ru/api/"
# Only the seller named in the shop's public offer may authorise this installation.
SELLER = "615422329003"
AGENT = "Kroog/1.0 (https://kroogvinyl.ru)"
LOCK = asyncio.Lock()
_challenges = {}


class Unavailable(Exception):
    """No trustworthy response. Never blindly replay a sale."""


class Reconnect(Unavailable):
    pass


def path():
    return Path(database.DB_PATH).resolve().with_name(".kroog-npd.enc")


def vault():
    secret = os.getenv("KROOG_WEB_SECRET", "").encode()
    if len(secret) < 32:
        raise Reconnect()
    return Fernet(base64.urlsafe_b64encode(hmac.digest(secret, b"kroog/npd/v1", "sha256")))


def load():
    try:
        return json.loads(vault().decrypt(path().read_bytes()))
    except (OSError, InvalidToken, ValueError):
        raise Reconnect() from None


def save(data):
    target = path()
    ciphertext = vault().encrypt(json.dumps(data).encode())
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
        try:
            f.write(ciphertext)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, target)
        finally:
            Path(f.name).unlink(missing_ok=True)


def device(key):
    return dict(sourceType="WEB", sourceDeviceId=key, appVersion="1.0.0",
                metaDetails={"userAgent": AGENT})


async def call(endpoint, body=None, *, token=None, query=None):
    headers = {"User-Agent": AGENT, "Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    else:
        headers["Referer"] = headers["Referrer"] = "https://lknpd.nalog.ru/auth/login"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as client:
            async with client.request("GET" if body is None else "POST", BASE + endpoint,
                                      headers=headers, json=body, params=query,
                                      allow_redirects=False) as r:
                if r.status in (401, 403):
                    raise Reconnect()
                if not 200 <= r.status < 300:
                    raise Unavailable()
                result = await r.json()
                if not isinstance(result, dict) or result.get("error"):
                    raise Unavailable()
                return result
    except (aiohttp.ClientError, TimeoutError, ValueError, OSError):
        raise Unavailable() from None


async def accept(reply, key, previous=None):
    token = reply.get("token")
    refresh = reply.get("refreshToken") or previous
    if not all(isinstance(x, str) and x for x in (token, refresh)):
        raise Reconnect()
    profile = reply.get("profile") or {}
    if not isinstance(profile, dict):
        raise Reconnect()
    if not profile.get("inn"):
        profile = await call("v1/user", token=token)
    if str(profile.get("inn")) != SELLER or profile.get("restrictedMode"):
        raise Reconnect()
    try:
        expiry = datetime.fromisoformat(reply["tokenExpireIn"].replace("Z", "+00:00")).timestamp()
    except (KeyError, AttributeError, ValueError, OverflowError):
        expiry = time.time() + 300
    save(dict(token=token, refresh=refresh, device=key, expiry=expiry))
    return token


async def access():
    data = load()
    if data["expiry"] > time.time() + 45:
        return data["token"]
    reply = await call("v1/auth/token", dict(refreshToken=data["refresh"],
                                             deviceInfo=device(data["device"])))
    return await accept(reply, data["device"], data["refresh"])


def expire():
    data = load()
    data["expiry"] = 0
    save(data)


def stamp(now):
    return datetime.fromtimestamp(now, MSK).isoformat(timespec="seconds")


async def configure(request):
    import shop
    import receipts
    shop.admin(request)
    data = await shop.payload(request)
    op = data.get("op")
    owner = request.get("web_session", config.ADMIN_ID)
    if op == "status":
        return web.json_response(receipts.summary())
    if op == "start":
        phone = re.sub(r"[ ()+\-]", "", str(data.get("phone", "")))
        if not re.fullmatch(r"[78][0-9]{10}", phone):
            raise web.HTTPBadRequest(text="Введи номер, привязанный к «Моему налогу», начиная с +7.")
        phone = "7" + phone[1:]
        shop.limit_requests(config.ADMIN_ID, "npd-sms", 1, 60)
        shop.limit_requests(config.ADMIN_ID, "npd-sms-daily", 8, 86400)
        try:
            vault()
            reply = await call("v2/auth/challenge/sms/start", dict(phone=phone, requireTpToBeActive=True))
            challenge = reply.get("challengeToken")
            if not isinstance(challenge, str) or not challenge:
                raise Unavailable()
        except Unavailable:
            raise web.HTTPConflict(text="Не удалось запросить СМС. Проверь номер в «Моём налоге» и повтори позже.") from None
        nonce = secrets.token_urlsafe(24)
        _challenges.clear()
        _challenges[owner] = (nonce, phone, challenge, time.monotonic()+300)
        def forget():
            if _challenges.get(owner,(None,))[0] == nonce:
                _challenges.pop(owner,None)
        asyncio.get_running_loop().call_later(300,forget)
        return web.json_response({"challenge":nonce})
    if op == "verify":
        shop.limit_requests(config.ADMIN_ID, "npd-code", 5, 300)
        item = _challenges.get(owner)
        if not item or item[0] != data.get("challenge") or item[3] <= time.monotonic():
            raise web.HTTPConflict(text="Срок запроса истёк. Запроси новый код.")
        code = data.get("code")
        if not isinstance(code, str) or not re.fullmatch("[0-9]{4,8}", code) or data.get("manual_only") is not True:
            raise web.HTTPBadRequest(text="Проверь код и подтверди настройки ручной оплаты.")
        async with LOCK:
            if _challenges.get(owner) != item:
                raise web.HTTPConflict(text="Запроси новый код.")
            key = secrets.token_urlsafe(16)[:21]
            try:
                reply = await call("v1/auth/challenge/sms/verify", dict(
                    phone=item[1], challengeToken=item[2], code=code, deviceInfo=device(key)))
                await accept(reply, key)
            except (Unavailable, OSError):
                raise web.HTTPConflict(text="Вход не подтверждён. Проверь код и аккаунт владельца мастерской. При необходимости запроси код заново.") from None
            _challenges.clear()
    elif op == "disconnect":
        async with LOCK:
            _challenges.clear()
            path().unlink(missing_ok=True)
            receipts.pause()
    elif op == "check":
        async with LOCK:
            try:
                profile = await call("v1/user", token=await access())
                if str(profile.get("inn")) != SELLER or profile.get("restrictedMode"):
                    raise Reconnect()
            except Unavailable:
                raise web.HTTPConflict(text="Не удалось подтвердить доступ. Если ошибка повторится, подключи заново.") from None
    else:
        raise web.HTTPBadRequest()
    return web.json_response(receipts.summary())
