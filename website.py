"""Standalone KROOG storefront. Run behind HTTPS, on a separate loopback port."""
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
    "GET": re.compile(r"/api/(catalog|profile|reviews|review-photo/[0-9]+)"),
    "POST": re.compile(r"/api/(quote|orders|inquiries|orders/[0-9]+/withdraw|email/send|email/check|pair)"),
}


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

    def sign(payload):
        return hmac.digest(secret, payload.encode(), "sha256").hex()

    def read_session(request):
        token = request.cookies.get(COOKIE, "")
        if not re.fullmatch(r"[0-9]{10}\.[a-f0-9]{48}\.[a-f0-9]{64}", token):
            return None
        payload, mac = token.rsplit(".", 1)
        if not hmac.compare_digest(mac, sign(payload)) or int(token[:10]) <= time.time():
            return None
        return GUEST_MAX - int(mac[:15], 16)

    @web.middleware
    async def browser(request, handler):
        if request.path.startswith("/api/"):
            # Allow only customer paths and methods.
            allowed = PUBLIC.get(request.method)
            if not allowed or not allowed.fullmatch(request.path):
                raise web.HTTPNotFound()
            uid = read_session(request)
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
            if request.path in {"/api/orders","/api/inquiries","/api/pair"}:
                shop.limit_requests(ip,"website-writes",30,600)
            if request.path=="/api/orders" and not verified:
                raise web.HTTPForbidden(text="Подтвердите электронную почту.")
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
        return response
    return browser


if __name__ == "__main__":
    import shop
    website = storefront(os.environ["KROOG_WEB_SECRET"].encode())
    web.run_app(shop.application(website=website), host="127.0.0.1", port=8091)
