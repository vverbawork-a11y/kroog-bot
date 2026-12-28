"""Browser email verification and optional Telegram pairing. No shared login authority."""
import asyncio
import base64
from contextlib import closing
from email.message import EmailMessage
import hashlib
import hmac
import ipaddress
import os
from pathlib import Path
import secrets
import smtplib
import ssl
import time
import tempfile

from aiohttp import web
from cryptography.fernet import Fernet, InvalidToken
import database
import account_links


class SendGate:
    """Cheap process-local gate before SQLite. Called on the web event loop."""
    BURST = 12
    PER_SECOND = 3

    def __init__(self):
        self.updated = time.monotonic()
        self.tokens = float(self.BURST)

    def admit(self):
        now = time.monotonic()
        self.tokens = min(self.BURST, self.tokens + (now - self.updated) * self.PER_SECOND)
        self.updated = now
        if self.tokens < 1:
            return False
        self.tokens -= 1
        return True


# Timestamps only. All website workers use the same persistent rolling windows.
SEND_LIMITS = ((12, 60), (60, 3600), (300, 86400))
CAPTCHA_AFTER = 3


def check_send_budget(db, now):
    """Caller holds BEGIN IMMEDIATE until the send reservation is recorded."""
    db.execute("DELETE FROM web_code_sends WHERE sent_at<=?", (now - 86400,))
    recent = [row[0] for row in db.execute(
        "SELECT sent_at FROM web_code_sends ORDER BY sent_at DESC")]
    wait = max((recent[count-1] + window - now for count, window in SEND_LIMITS
                if len(recent) >= count), default=0)
    if wait > 0:
        import math
        raise web.HTTPTooManyRequests(
            text="Слишком много запросов на коды. Попробуйте позже. Уже полученный код можно ввести.",
            headers={"Retry-After": str(math.ceil(wait)), "Cache-Control": "no-store"})
    return len(recent) >= CAPTCHA_AFTER and recent[CAPTCHA_AFTER-1] > now - 60


def digest(secret, value):
    return hmac.digest(secret,value.encode(),"sha256").hex()


def email_user_id(key):
    """Use the exact verified login key, never the shared stock limit."""
    return -(1<<61)-int(key[:15],16)


def address_key(secret,email):
    local,domain=email.lower().rsplit("@",1)
    domain = {"googlemail.com":"gmail.com","ya.ru":"yandex.ru"}.get(domain,domain)
    local=local.split("+",1)[0]
    if domain=="gmail.com":
        local=local.replace(".","")
    return -(1<<61)-int(digest(secret,"stock:"+local+"@"+domain)[:15],16)


def client_key(request,secret):
    peer=ipaddress.ip_address(request.remote or "127.0.0.1")
    if peer.is_loopback and request.headers.get("X-Real-IP"):
        try:
            peer=ipaddress.ip_address(request.headers["X-Real-IP"])
        except ValueError:
            raise web.HTTPBadRequest()
    network=ipaddress.ip_network((peer,64 if peer.version==6 else 32),strict=False)
    return -int(digest(secret,"ip:"+str(network))[:15],16)


def send(email,code):
    mail_message(email,"Код подтверждения KROOG",f"Ваш код для магазина KROOG — {code}. Действует 10 минут. Никому не сообщайте код.")


def mail_path():
    return Path(database.DB_PATH).resolve().with_name(".kroog-mail.enc")


def mail_vault():
    secret = os.environ["KROOG_WEB_SECRET"].encode()
    if len(secret) < 32:
        raise ValueError("Mail vault unavailable")
    scope = "kroog/smtp/v1/" + os.environ["KROOG_SMTP_USER"]
    return Fernet(base64.urlsafe_b64encode(hmac.digest(secret,scope.encode(),"sha256")))


def mail_password():
    try:
        saved = mail_path().read_bytes()
    except FileNotFoundError:
        return os.environ["KROOG_SMTP_PASSWORD"]
    try:
        return mail_vault().decrypt(saved).decode()
    except InvalidToken:
        raise ValueError("Mail configuration unavailable") from None


def save_mail_password(password):
    dest = mail_path()
    sealed = mail_vault().encrypt(password.encode())
    with tempfile.NamedTemporaryFile(dir=dest.parent,delete=False) as out:
        try:
            out.write(sealed)
            out.flush()
            os.fsync(out.fileno())
            os.replace(out.name,dest)
        finally:
            Path(out.name).unlink(missing_ok=True)


mail_ready = None


def smtp_transaction(message=None,password=None):
    global mail_ready
    try:
        with smtplib.SMTP_SSL(os.environ["KROOG_SMTP_HOST"],int(os.getenv("KROOG_SMTP_PORT","465")),
                              context=ssl.create_default_context(),timeout=10) as mail:
            mail.login(os.environ["KROOG_SMTP_USER"],password if password is not None else mail_password())
            if message is not None:
                mail.send_message(message)
    except smtplib.SMTPAuthenticationError:
        if password is None:
            mail_ready = False
        raise
    if password is not None:
        save_mail_password(password)
    mail_ready = True


async def check_outgoing_mail(app):
    async def probe():
        try:
            await asyncio.to_thread(smtp_transaction)
        except (OSError,ValueError,KeyError,smtplib.SMTPException):
            pass
    job = asyncio.create_task(probe())
    yield
    job.cancel()
    await asyncio.gather(job, return_exceptions=True)


async def setup_mail(request):
    import shop
    shop.admin(request)
    data = await shop.payload(request)
    shop.limit_requests(shop.identity(request)["id"], "smtp-configuration", 4, 600)
    password = data.get("password")
    if password is not None and (not isinstance(password,str) or not 1<=len(password)<=256
                                 or any(c in password for c in "\r\n\0")):
        raise web.HTTPBadRequest(text="Проверьте пароль почтового ящика.")
    try:
        await asyncio.to_thread(smtp_transaction,password=password)
    except smtplib.SMTPAuthenticationError:
        raise web.HTTPConflict(text="Почтовый сервер отклонил пароль. Укажите актуальный пароль ящика.") from None
    except (OSError,ValueError,KeyError,smtplib.SMTPException):
        raise web.HTTPConflict(text="Проверка почтового сервера не удалась. Настройки не изменены.") from None
    return web.json_response({"ok":True})


def mail_message(email,subject,body):
    user=os.environ["KROOG_SMTP_USER"]
    message=EmailMessage()
    message["From"]=os.getenv("KROOG_SMTP_FROM",user)
    message["To"]=email
    message["Subject"]=subject
    message.set_content(body)
    smtp_transaction(message)


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS web_challenges(
        session INTEGER PRIMARY KEY, email_key TEXT, proof TEXT, expires INTEGER, tries INTEGER)""")
    db.execute("DELETE FROM web_challenges WHERE expires<=?",(int(time.time()),))


def captcha(db, secret, session, data, now):
    """Local single-use challenge after repeated requests; no third party widget."""
    from PIL import Image, ImageDraw, ImageFont
    import base64
    from io import BytesIO
    db.execute("""CREATE TABLE IF NOT EXISTS web_captcha(
        session INTEGER PRIMARY KEY, proof TEXT, expires INTEGER)""")
    db.execute("DELETE FROM web_captcha WHERE expires<=?",(now,))
    row=db.execute("SELECT proof FROM web_captcha WHERE session=?",(session,)).fetchone()
    db.execute("DELETE FROM web_captcha WHERE session=?",(session,))
    def proof(answer):
        return digest(secret,f"captcha:{session}:{answer}")
    if row and hmac.compare_digest(row[0],proof(str(data.get("answer","")))):
        return None
    answer="".join(secrets.choice("23456789") for _ in range(5))
    db.execute("INSERT INTO web_captcha VALUES(?,?,?)",(session,proof(answer),now+180))
    image=Image.new("RGB",(206,62),"#dad3ff")
    draw=ImageDraw.Draw(image)
    font=ImageFont.load_default(size=34)
    for i,digit in enumerate(answer):
        draw.text((13+37*i,4+secrets.randbelow(14)),digit,font=font,fill="#4a1513")
    for _ in range(4):
        draw.line((0,secrets.randbelow(62),206,secrets.randbelow(62)),fill="#fc3e09")
    output=BytesIO()
    image.save(output,"PNG")
    return web.json_response({"challenge":base64.b64encode(output.getvalue()).decode()})


def send_pair(email,code):
    mail_message(email,"Привязка Telegram к сайту Круга",
                 f"Код привязки — {code}. Введите его только в Mini App «Круга», если сами начали привязку. "
                 "Промокоды, заказы и черновики станут видны в обоих профилях. Никому не передавайте код. "
                 "Если вы не запрашивали привязку, проигнорируйте письмо. Код действует 10 минут.")


pair_gate=SendGate()


async def pair_email(request):
    import shop
    uid=shop.identity(request)["id"]
    secret=os.environ.get("KROOG_WEB_SECRET","").encode()
    if uid<=0 or "web_guest" in request or len(secret)<32:
        raise web.HTTPForbidden(text="Откройте Mini App через Telegram.")
    if request.path.endswith("/send") and not pair_gate.admit():
        raise web.HTTPTooManyRequests(text="Повторите через минуту.")
    # Website sessions are negative. Only signed Telegram identities use this namespace.
    return await challenge(request,secret,uid,client_key(request,secret),linking=True)


async def challenge(request, secret, session, ip, *, linking=False):
    import shop
    from website import contact
    data=await shop.payload(request)
    email=contact(data).lower()
    key=digest(secret,"email:"+email)
    buyer=address_key(secret,email)
    now=int(time.time())
    def proof(value):
        return digest(secret,f"{session}:{key}:{value}")
    if request.path.endswith("/check"):
        shop.limit_requests(ip,"email-check",30,600)
        supplied=str(data.get("code",""))
        with closing(database.get_connection()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            setup(db)
            row=db.execute("SELECT * FROM web_challenges WHERE session=?",(session,)).fetchone()
            if not row or row["tries"]>=5:
                raise web.HTTPBadRequest(text="Запросите новый код.")
            valid=row["email_key"]==key and hmac.compare_digest(row["proof"],proof(supplied))
            if valid:
                db.execute("DELETE FROM web_challenges WHERE session=?",(session,))
            else:
                db.execute("UPDATE web_challenges SET tries=tries+1 WHERE session=?",(session,))
        if not valid:
            raise web.HTTPBadRequest(text="Неверный код.")
        if linking:
            with closing(database.get_connection()) as db,db:
                db.execute("BEGIN IMMEDIATE")
                account_links.bind(db,session,email_user_id(key),buyer,sharing=True)
            return web.json_response({"ok":True,"shared":True})
        response=web.json_response({"ok":True})
        body=f"{now+2592000}.{buyer}.{key}"
        response.set_cookie("__Host-buyer",body+"."+proof(body),secure=True,httponly=True,
                            samesite="Lax",path="/",max_age=2592000)
        return response
    count = shop.limit_requests(ip,"email-ip",24,3600)
    with closing(database.get_connection()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        timestamp = time.time()
        now = int(timestamp)
        busy = check_send_budget(db, timestamp)
        # A corrected address should work straight away. Check the recipient
        # before showing a captcha so a successful answer isn't wasted on a wait.
        recipient = -int(digest(secret, f"resend:{session}:{buyer}")[:15], 16)
        limits = [(recipient, "email-minute", 1, 60), (session, "email-corrections", 3, 60),
                  (buyer, "email-send", 3, 3600)]
        if busy or count > CAPTCHA_AFTER:
            for limit in limits:
                shop.take_limit(db, *limit, now, check_only=True)
            response=captcha(db,secret,session,data,now)
            if response is not None:
                return response
        reservations=[]
        for limit in limits:
            shop.take_limit(db, *limit, now)
            started=db.execute("SELECT started FROM api_limits WHERE user_id=? AND bucket=?",limit[:2]).fetchone()[0]
            reservations.append((*limit[:2],started))
        code=f"{secrets.randbelow(1000000):06d}"
        setup(db)
        # Charge before SMTP, including failures. No network I/O under the lock.
        db.execute("INSERT INTO web_code_sends(sent_at) VALUES(?)", (timestamp,))
        db.execute("INSERT OR REPLACE INTO web_challenges VALUES(?,?,?,?,0)",(session,key,proof(code),now+600))
    try:
        await asyncio.to_thread(send_pair if linking else send,email,code)
    except smtplib.SMTPAuthenticationError:
        # A rejected sender login cannot have delivered the code. Keep the
        # IP and global abuse limits, but allow this buyer to retry immediately.
        with closing(database.get_connection()) as db,db:
            db.execute("DELETE FROM web_challenges WHERE session=? AND proof=?",(session,proof(code)))
            db.executemany("""UPDATE api_limits SET count=count-1
                              WHERE user_id=? AND bucket=? AND started=? AND count>0""",reservations)
        raise web.HTTPServiceUnavailable(text="Сейчас не удалось отправить код. Попробуйте позже.") from None
    except (OSError,KeyError,ValueError,smtplib.SMTPException):
        raise web.HTTPServiceUnavailable(text="Сейчас не удалось отправить код. Попробуйте позже.")
    return web.json_response({"ok":True})


def verified(request,secret,session):
    parts=request.cookies.get("__Host-buyer","").split(".")
    if len(parts)!=4:
        return None
    expiry,user,key,signature=parts
    body=".".join(parts[:3])
    if not hmac.compare_digest(signature.encode(),digest(secret,f"{session}:{key}:{body}").encode()):
        return None
    if int(expiry)<=time.time():
        return None
    # Exact email owns its history. Alias normalisation affects limits only.
    request["email_matches"]=lambda email: digest(secret,"email:"+email.lower())==key
    request["finance_key"]=key
    request["limit_owner"]=int(user)
    return email_user_id(key)


def issue_pair_code(db,uid,sharing):
    now=int(time.time())
    db.execute("DELETE FROM buyer_codes WHERE until_ts<=?",(now,))
    code=secrets.token_hex(6)
    db.execute("INSERT OR REPLACE INTO buyer_codes(digest,telegram,until_ts,sharing) VALUES(?,?,?,?)",
               (hashlib.sha256(code.encode()).hexdigest(),uid,now+600,int(sharing)))
    return code


async def pair(request):
    import shop
    uid=shop.identity(request)["id"]
    data=await shop.payload(request)
    now=int(time.time())
    with closing(database.get_connection()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM buyer_codes WHERE until_ts<=?",(now,))
        if uid>0:
            code=issue_pair_code(db,uid,data.get("sharing") is True)
            return web.json_response({"code":code})
        owner=request.get("limit_owner")
        if owner is None:
            raise web.HTTPForbidden(text="Сначала подтвердите почту.")
        hashed=hashlib.sha256(str(data.get("code","")).strip().lower().encode()).hexdigest()
        row=db.execute("SELECT telegram,sharing FROM buyer_codes WHERE digest=?",(hashed,)).fetchone()
        if not row:
            raise web.HTTPBadRequest(text="Код не найден или истёк.")
        account_links.bind(db,row[0],uid,owner,sharing=bool(row[1] and data.get("sharing") is True))
    return web.json_response({"ok":True})
