"""Narrow, owner-authorised adapter for the unofficial lknpd web interface.

There is deliberately no generic proxy or password login. The SMS challenge is
ephemeral. The refresh credential stays outside the shop database and backups.
"""
import asyncio
import base64
from contextlib import closing
from datetime import datetime
from email.utils import parsedate_to_datetime
import math
import ssl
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
CONFIG = "v1/configuration"
# Only the seller named in the shop's public offer may authorise this installation.
SELLER = "615422329003"
AGENT = "Kroog/1.0 (https://kroogvinyl.ru)"
LOCK = asyncio.Lock()
_challenges = {}


class Unavailable(Exception):
    """Only local categories, never an upstream body, number, code or token."""
    def __init__(self, reason="unknown", status=None, retry=0):
        super().__init__(reason)
        self.reason, self.status, self.retry = reason, status, retry


class Reconnect(Unavailable):
    pass


def retry_after(value):
    try:
        seconds = int(value) if value.isdigit() else math.ceil(parsedate_to_datetime(value).timestamp()-time.time())
        return max(0, min(seconds, 86400))
    except (ValueError, OverflowError, TypeError, AttributeError, OSError):
        return 0


def http_failure(status, retry, data=None):
    # Do not pass through arbitrary error messages. Some repeat the phone or code.
    raw = data if isinstance(data,dict) else {}
    text = " ".join(str(raw.get(k,""))[:300] for k in
                    ("code","error","message","errorCode","errors","detail","description")).lower()
    if status==429 or any(s in text for s in ("too_many", "rate_limit", "слишком много", "превышен лимит")):
        return Unavailable("throttle",status,retry or 120)
    if "captcha" in text or "капч" in text or "робот" in text:
        return Unavailable("captcha",status,retry)
    if any(s in text for s in ("registration.sms.verification.not.expired",
                                "phone.change.has.not.expire","already_sent","already_exist",
                                "код ещё действует","код еще действует","повторный запрос")):
        return Unavailable("pending",status,retry or 120)
    if "taxpayer.not.active" in text:
        return Unavailable("inactive",status,retry)
    if "devicedata" in text or "sourcetype" in text:
        return Unavailable("device",status,retry)
    if status in (401,403):
        return Reconnect("denied",status,retry)
    if status >= 500:
        return Unavailable("server",status,retry)
    if any(s in text for s in ("invalid_phone","phone.invalid","неверный телефон",
                               "неверный номер","некорректный номер","номер не зарегистрирован")):
        return Unavailable("phone",status,retry)
    if 300 <= status < 400:
        return Unavailable("redirect",status,retry)
    return Unavailable("rejected",status,retry)


def reason_text(error, *, verify=False):
    message = {
        "tls":"Сервер не смог проверить защищённое соединение с ФНС. СМС повторно не запрашивай.",
        "network":"Сервер мастерской не смог соединиться с ФНС. Проверь связь кнопкой ниже.",
        "timeout":"ФНС не ответила вовремя. Статус запроса неизвестен.",
        "server":"Сервис ФНС временно недоступен.",
        "redirect":"ФНС перенаправила запрос. Проверь доступ в официальном кабинете.",
        "format":"ФНС вернула неожиданный ответ. Подтвердить запрос не удалось.",
        "denied":"ФНС отклонила запрос на вход. Проверь доступ в официальном кабинете.",
        "captcha":"Для входа по СМС нужна капча ФНС. Выбери «Настроить авточеки на компьютере» выше. На авточеки Сбера это не влияет.",
        "inactive":"ФНС не подтвердила активный статус плательщика НПД.",
        "device":"ФНС не приняла сведения об устройстве. Повторять запрос с тем же номером не нужно.",
        "config":"Не удалось получить условия входа от ФНС.",
        "phone":"ФНС не приняла номер. Проверь телефон, привязанный к «Моему налогу».",
        "throttle":"ФНС ограничила частоту запросов.",
        "pending":"ФНС пока не разрешает повторный запрос кода.",
        "account":"ФНС не подтвердила аккаунт владельца мастерской.",
        "vault":"На сервере не настроено защищённое хранение доступа. СМС не запрашивалась.",
    }.get(error.reason)
    if not message:
        message = ("Не удалось подтвердить вход. Проверь код и срок его действия." if verify else
                   "ФНС отклонила запрос СМС. Причину определить не удалось.")
    return message + (f" (HTTP {error.status})" if error.status and error.status>=300 else "")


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


async def exchange(endpoint, body=None, *, token=None, query=None):
    url = BASE+endpoint
    headers = {"User-Agent": AGENT, "Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    else:
        headers["Referer"] = "https://lknpd.nalog.ru/auth/login"
        if endpoint == CONFIG:
            headers["Cache-Control"] = "no-cache"
    try:
        timeout = aiohttp.ClientTimeout(total=4 if endpoint == CONFIG else 13,connect=6)
        async with aiohttp.ClientSession(timeout=timeout) as client:
            async with client.request("GET" if body is None else "POST", url,
                                      headers=headers, json=body, params=query,
                                      allow_redirects=False) as r:
                pause = retry_after(r.headers.get("Retry-After", ""))
                # FNS gateways may label a valid JSON response as text/plain.
                try:
                    result = await r.json(content_type=None,encoding="utf-8")
                except (ValueError,UnicodeError):
                    result = None
                if not 200 <= r.status < 300 or (isinstance(result,dict) and result.get("error")):
                    raise http_failure(r.status,pause,result)
                if not isinstance(result,dict):
                    raise Unavailable("format",r.status)
                return result
    except (aiohttp.ClientSSLError, ssl.SSLError):
        raise Unavailable("tls") from None
    except TimeoutError:
        raise Unavailable("timeout") from None
    except aiohttp.ClientConnectorError:
        raise Unavailable("network") from None
    except (aiohttp.ClientError,ValueError,OSError):
        raise Unavailable("unknown") from None


async def call(endpoint, body=None, *, token=None, query=None):
    return await exchange(endpoint,body,token=token,query=query)


async def sms_options():
    """Public configuration only. Fail closed if FNS changes the web login rules."""
    try:
        vault()
    except Reconnect:
        return dict(available=False,note=reason_text(Unavailable("vault")))
    try:
        info = await exchange(CONFIG)
        platform = info.get("platformStatus")
        if not isinstance(platform,dict) or type(platform.get("up")) is not bool:
            raise Unavailable("config")
        if not platform["up"]:
            raise Unavailable("server")
        flags = (info.get("useCaptcha"),info.get("useWebCaptcha"))
        if any(flag is True for flag in flags):
            raise Unavailable("captcha")
        if not all(flag is False for flag in flags):
            raise Unavailable("config")
    except Unavailable as error:
        if error.reason not in {"captcha","server","network","tls","throttle"}:
            error = Unavailable("config",error.status)
        return dict(available=False,note=reason_text(error)+" СМС не запрашивали.")
    return dict(available=True,note="ФНС не требует капчу. СМС не запрашивали.")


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
        raise Reconnect("account")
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


# Rate limits are shared by both owner interfaces and survive service restarts.
def cooldown(db, now, verify=False):
    timed = {"npd-code":(5,300)} if verify else {"npd-sms":(1,60),"npd-sms-daily":(8,86400)}
    waits = [(0,"")]
    rows = db.execute("SELECT bucket,started,count FROM api_limits WHERE user_id=? AND bucket LIKE 'npd-%'",
                      (config.ADMIN_ID,))
    for key,started,count in rows:
        if key in timed and count>=timed[key][0]:
            title = {"npd-code":"Пауза после попыток ввода кода.",
                     "npd-sms":"Пауза между запросами СМС.",
                     "npd-sms-daily":"Достигнут суточный лимит запросов СМС в мастерской."}[key]
            waits.append((started+timed[key][1]-now,title))
        if key=="npd-remote" or (key=="npd-sms-valid" and not verify):
            waits.append((started+count-now,"Пауза ФНС." if key=="npd-remote" else "Предыдущий код ещё действует."))
    left,note=max(waits)
    return {"wait":max(0,left),"note":note if left>0 else ""}


def reserve(verify=False):
    import shop
    with closing(database.get_connection()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        now = int(time.time())
        state = cooldown(db,now,verify)
        if state["wait"]:
            raise web.HTTPTooManyRequests(text=state["note"],headers={"Retry-After":str(state["wait"])})
        if verify:
            shop.take_limit(db,config.ADMIN_ID,"npd-code",5,300,now)
        else:
            shop.take_limit(db,config.ADMIN_ID,"npd-sms",1,60,now)
            shop.take_limit(db,config.ADMIN_ID,"npd-sms-daily",8,86400,now)


def pause(db, key, seconds):
    db.execute("INSERT OR REPLACE INTO api_limits(user_id,bucket,started,count) VALUES(?,?,?,?)",
               (config.ADMIN_ID,key,int(time.time()),seconds))


def failed(error, verify=False):
    with closing(database.get_connection()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        # A definite refusal or a failure before connecting did not send an SMS.
        # Keep the short anti-spam pause. Count uncertain results conservatively.
        if not verify and (error.reason in {"network","tls","throttle","pending","phone","captcha"}
                           or (error.status and 400<=error.status<500 and error.status!=408)):
            db.execute("""UPDATE api_limits SET count=max(0,count-1)
                          WHERE user_id=? AND bucket='npd-sms-daily'""",(config.ADMIN_ID,))
        if error.retry:
            pause(db,"npd-remote",error.retry)
        elif not verify and error.reason in {"timeout","format","unknown"}:
            pause(db,"npd-sms-valid",120)
        state = cooldown(db,int(time.time()),verify)
    cls = web.HTTPTooManyRequests if error.reason=="throttle" else web.HTTPConflict
    headers = {"Retry-After":str(state["wait"])}
    if not verify and error.reason in {"captcha","device"}:
        headers["X-Kroog-SMS"] = "unavailable"
    raise cls(text=reason_text(error,verify=verify),headers=headers) from None


def session_state(owner):
    import receipts
    state = receipts.summary()
    with closing(database.get_connection()) as db:
        state["sms"] = cooldown(db,int(time.time()))
        state["verification"] = cooldown(db,int(time.time()),True)
    item = _challenges.get((str(database.DB_PATH),owner))
    if item and item[3]>time.monotonic():
        state.update(challenge=item[0],expires_in=math.ceil(item[3]-time.monotonic()))
    return state


async def begin(owner, data):
    phone = re.sub(r"[\s()\-\u2010-\u2015]", "", str(data.get("phone","")))
    if not re.fullmatch(r"(?:\+?7|8)?9[0-9]{9}", phone):
        raise web.HTTPBadRequest(text="Введи мобильный номер из «Моего налога» в формате +7 900 000-00-00.")
    phone = "7"+phone[-10:]
    # Even a stale client must never submit a phone when a human check is required.
    # Check before reserving either SMS counter, then reserve atomically under LOCK.
    with closing(database.get_connection()) as db:
        state = cooldown(db,int(time.time()))
    if state["wait"]:
        raise web.HTTPTooManyRequests(text=state["note"],headers={"Retry-After":str(state["wait"])})
    options = await sms_options()
    if not options["available"]:
        raise web.HTTPConflict(text=options["note"],headers={"X-Kroog-SMS":"unavailable"})
    reserve()
    try:
        reply = await call("v2/auth/challenge/sms/start", dict(
            phone=phone, requireTpToBeActive=True, deviceData={"sourceType":"WEB"}))
        challenge = reply.get("challengeToken")
        if not isinstance(challenge,str) or not challenge:
            raise Unavailable("format")
    except Unavailable as error:
        failed(error)
    ttl = reply.get("expireIn")
    ttl = ttl if type(ttl) is int and 0<ttl<=600 else 120
    with closing(database.get_connection()) as db,db:
        pause(db,"npd-sms-valid",ttl)
    nonce = secrets.token_urlsafe(24)
    _challenges.clear()
    key=(str(database.DB_PATH),owner)
    _challenges[key] = (nonce,phone,challenge,time.monotonic()+ttl)
    def forget():
        if _challenges.get(key,(None,))[0]==nonce:
            _challenges.pop(key,None)
    asyncio.get_running_loop().call_later(ttl,forget)
    return web.json_response({"challenge":nonce,"expires_in":ttl})


async def configure(request):
    import shop
    import receipts
    shop.admin(request)
    data = await shop.payload(request)
    op = data.get("op")
    owner = request.get("web_session", config.ADMIN_ID)
    if op == "status":
        state = session_state(owner)
        if not state["connected"] and not state.get("challenge"):
            state["login"] = await sms_options()
        return web.json_response(state)
    if op == "diagnose":
        shop.limit_requests(config.ADMIN_ID,"npd-diagnose",3,60)
        return web.json_response(await sms_options())
    if op == "start":
        async with LOCK:
            return await begin(owner,data)
    if op == "verify":
        session_key=(str(database.DB_PATH),owner)
        item = _challenges.get(session_key)
        if not item or item[0] != data.get("challenge") or item[3] <= time.monotonic():
            raise web.HTTPConflict(text="Срок запроса истёк. Запроси новый код.")
        code = data.get("code")
        if not isinstance(code, str) or not re.fullmatch("[0-9]{4,8}", code) or data.get("manual_only") is not True:
            raise web.HTTPBadRequest(text="Проверь код и подтверди настройки ручной оплаты.")
        async with LOCK:
            if _challenges.get(session_key) != item or item[3]<=time.monotonic():
                raise web.HTTPConflict(text="Запроси новый код.")
            reserve(True)
            key = secrets.token_urlsafe(16)[:21]
            try:
                reply = await call("v1/auth/challenge/sms/verify", dict(
                    phone=item[1], challengeToken=item[2], code=code, deviceInfo=device(key)))
                await accept(reply, key)
            except Unavailable as error:
                failed(error,True)
            except OSError:
                raise web.HTTPConflict(text="Не удалось сохранить подключение на сервере.") from None
            _challenges.clear()
            with closing(database.get_connection()) as db,db:
                db.execute("DELETE FROM api_limits WHERE user_id=? AND bucket='npd-sms-valid'",(config.ADMIN_ID,))
    elif op == "disconnect":
        async with LOCK:
            with closing(database.get_connection()) as db:
                if db.execute("SELECT 1 FROM checkout_settings WHERE provider='yk' AND external_receipt=0 AND via_browser=0").fetchone() or db.execute(
                        "SELECT 1 FROM yk_invoice WHERE state IN ('creating','pending') AND external_receipt=0 AND via_browser=0").fetchone():
                    raise web.HTTPConflict(text="Сначала переключи оплату с ЮKassa и дождись завершения открытых платежей.")
                if db.execute("""SELECT 1 FROM fiscal_receipts WHERE yk_payment_id IS NOT NULL
                             AND state IN ('new','issuing','lookup')""").fetchone():
                    raise web.HTTPConflict(text="Дождись завершения выпуска чеков ЮKassa.")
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
    state = session_state(owner)
    if op == "disconnect":
        state["login"] = await sms_options()
    return web.json_response(state)
