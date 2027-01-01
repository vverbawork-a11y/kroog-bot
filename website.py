"""Standalone KROOG storefront. Run behind HTTPS, on a separate loopback port."""
from contextlib import closing
import database
import config
import verification
import hmac
import os
import re
import secrets
import time
from aiohttp import web

COOKIE = "__Host-kroog"
LIFETIME = 30 * 86400
GUEST_MAX = -(1 << 61)
PUBLIC = {
    "GET": re.compile(r"/api/(finance|delivery/[0-9]+|catalog|promo-codes|telegram-link|drafts(?:/[0-9a-f]{32}(?:/[0-9a-f]{32})?)?|profile|reviews(?:/[0-9]+)?|review-photo/[0-9]+)"),
    "POST": re.compile(r"/api/(finance|cdek/buyer|postal/buyer|ozon/buyer|delivery/[0-9]+(?:/cdek)?|quote|orders|order-upload|review-upload/[0-9]+|reviews/[0-9]+|inquiries|orders/[0-9]+/withdraw|email/send|email/check|promo-codes/add|telegram-link|drafts/(?:save|remove|file)|logout|pair)"),
}


# Paired limits use a normalised address. Never use that alone for permissions.
OWNER_EMAIL = os.getenv("KROOG_WEB_ADMIN_EMAIL", "v.verba.work@gmail.com").strip().lower()
MANAGER = {
    "GET": re.compile(r"/api/(orders(?:/[0-9]+(?:/delivery|/artwork/[a-z0-9_]+)?)?|promos|inquiries|privacy/journal)"),
    "POST": re.compile(r"/api/(backups|npd|checkout|labels|mail/setup|delivery-balances|cdek/setup|ozon/setup|postal/quote|postal/setup|stock|promos(?:/(?:[0-9]+|recipient))?|inquiries/[0-9]+/delete|orders/cancel-tests|orders/[0-9]+/(stage|package|cdek|postal|ozon|pickup|hide|delivery|cancel|paid|reservation|made|defer|complete|privacy|invoice|receipt)|reviews/[0-9]+/(?:moderate|reply)|robokassa/test)"),
}


def owner_session(request):
    if not OWNER_EMAIL or config.ADMIN_ID <= 0 or not request["email_matches"](OWNER_EMAIL):
        return False
    with closing(database.get_connection()) as db:
        return bool(db.execute("""SELECT 1 FROM buyer_links WHERE telegram=? AND browser=?
                               AND (profile_id IS NULL OR profile_id=?)""",
                               (config.ADMIN_ID,request["limit_owner"],
                                verification.email_user_id(request["finance_key"]))).fetchone())


def contact(data):
    value = data.get("contact")
    if isinstance(value, str):
        value = value.strip()
        if len(value) <= 254 and re.fullmatch(
            r"[a-zA-Z0-9_+%-]+(?:\.[a-zA-Z0-9_+%-]+)*@(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}", value
        ) and len(value.split("@")[0]) <= 64:
            return value
    raise web.HTTPBadRequest(text="Проверьте адрес электронной почты.")


def storefront(secret, origin="https://kroogvinyl.ru"):
    if len(secret) < 32:
        raise ValueError("Use a separate random website key of at least 32 bytes")
    send_gate = verification.SendGate()

    with closing(database.get_connection()) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS web_revoked (
            session INTEGER PRIMARY KEY, expires INTEGER NOT NULL)""")
        db.execute("DELETE FROM web_revoked WHERE expires<=?", (int(time.time()),))

    def sign(payload):
        return hmac.digest(secret, payload.encode(), "sha256").hex()

    def read_session(request):
        token = request.cookies.get(COOKIE, "")
        if not re.fullmatch(r"[0-9]{10}\.[a-f0-9]{48}\.[a-f0-9]{64}", token):
            return None
        payload, mac = token.rsplit(".", 1)
        if not hmac.compare_digest(mac, sign(payload)) or int(token[:10]) <= time.time():
            return None
        uid = GUEST_MAX - int(mac[:15], 16)
        with closing(database.get_connection()) as db:
            if db.execute("SELECT 1 FROM web_revoked WHERE session=?", (uid,)).fetchone():
                return None
        return uid

    @web.middleware
    async def browser(request, handler):
        if request.path=="/api/receipt-device":
            import receipt_device
            return await receipt_device.device(request)
        if request.path.startswith("/api/"):
            manager = MANAGER.get(request.method)
            protected = bool(manager and manager.fullmatch(request.path))
            allowed = PUBLIC.get(request.method)
            if not protected and (not allowed or not allowed.fullmatch(request.path)):
                raise web.HTTPNotFound()
            if request.path == "/api/email/send":
                if request.headers.get("Origin") != origin:
                    raise web.HTTPForbidden()
                if not send_gate.admit():
                    return web.Response(status=429, text="Слишком много запросов. Попробуйте чуть позже.",
                                        headers={"Retry-After": "1", "Cache-Control": "no-store"})
            uid = read_session(request)
            if uid is None and protected:
                raise web.HTTPNotFound()
            if uid is None:
                raise web.HTTPUnauthorized(text="Обновите страницу, чтобы продолжить.")
            if request.method == "POST" and request.headers.get("Origin") != origin:
                raise web.HTTPForbidden()
            import shop
            ip=verification.client_key(request,secret)
            if request.path.startswith("/api/email/"):
                if request.content_length is None or request.content_length > 2048:
                    raise web.HTTPBadRequest()
                return await verification.challenge(request,secret,uid,ip)
            verified=verification.verified(request,secret,uid)
            if verified:
                request["web_session"]=uid
            if verified and owner_session(request):
                request["web_manager"]=True
                request["promo_email_key"]=lambda email: verification.digest(secret,"email:"+email.lower())
            elif protected:
                raise web.HTTPNotFound()
            if request.path == "/api/logout":
                if verified is not None:
                    with closing(database.get_connection()) as db, db:
                        db.execute("DELETE FROM telegram_link_requests WHERE session=?", (uid,))
                        db.execute("DELETE FROM web_revoked WHERE expires<=?", (int(time.time()),))
                        db.execute("INSERT OR REPLACE INTO web_revoked VALUES (?,?)",
                                   (uid, int(request.cookies[COOKIE][:10])))
                response = web.json_response({"ok": True}, headers={"Cache-Control": "no-store"})
                for name in (COOKIE, "__Host-buyer"):
                    response.set_cookie(name, "", max_age=0, path="/", secure=True,
                                        httponly=True, samesite="Lax")
                return response
            if request.path in {"/api/orders","/api/inquiries","/api/pair"} or (
                    request.path == "/api/telegram-link" and request.method=="POST"):
                shop.limit_requests(ip,"website-writes",30,600)
            if (request.path in ("/api/orders","/api/order-upload","/api/cdek/buyer","/api/ozon/buyer","/api/postal/buyer") or request.path.startswith("/api/delivery/")) and not verified:
                raise web.HTTPForbidden(text="Подтвердите электронную почту.")
            if re.fullmatch(r"/api/(?:reviews|review-upload)/[0-9]+", request.path) and not verified:
                raise web.HTTPForbidden(text="Для отзыва подтвердите электронную почту.")
            if request.path == "/api/order-upload":
                request["web_upload_ip"] = ip
            request["web_guest"] = verified or uid
        response = await handler(request)
        if request.path == "/" and read_session(request) is None:
            payload = f"{int(time.time()) + LIFETIME}.{secrets.token_hex(24)}"
            response.set_cookie(COOKIE, payload+"."+sign(payload), path="/", secure=True,
                                httponly=True, samesite="Lax", max_age=LIFETIME)
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; media-src 'self' blob:; frame-ancestors 'self'; "
            "base-uri 'none'; object-src 'none'; form-action 'self'")
        if request.path=="/robokassa/pay":
            response.headers["Content-Security-Policy"]=(
                "default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'unsafe-inline'; font-src 'self'; "
                "base-uri 'none'; frame-ancestors 'none'; form-action https://auth.robokassa.ru")
        return response
    return browser


if __name__ == "__main__":
    import shop
    website = storefront(os.environ["KROOG_WEB_SECRET"].encode())
    web.run_app(shop.application(website=website), host="127.0.0.1", port=8091)
