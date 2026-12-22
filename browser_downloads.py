"""One-time handoff from Telegram Web's sandbox to a normal browser tab."""
import asyncio
import secrets
import tempfile
from pathlib import Path

from aiohttp import web

import artwork


TTL = 300
MAX_PDF = 256 * 1024 * 1024
PDF_NAMES = {"labels": "KROOG_LABELS_A4.pdf", "graphtec": "KROOG_LABELS_A4_Graphtec.pdf",
             "sleeve": "KROOG_SLEEVE_594x650.pdf"}
HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
           "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex, nofollow"}
EXPIRED = "Ссылка уже использована или устарела. Вернитесь в заказ и скачайте файл ещё раз."


def install(app, admin, serve_original):
    # Kept only in this app's process. No permanent files, public paths or order data in URLs.
    tickets = {}

    def remove(key):
        item = tickets.pop(key, None)
        if item:
            item["timer"].cancel()
            if "file" in item:
                item["file"].close()

    def issue(item):
        if len(tickets) >= 32:
            remove(next(iter(tickets)))
        key = secrets.token_urlsafe(32)
        item["timer"] = asyncio.get_running_loop().call_later(TTL, remove, key)
        tickets[key] = item
        return key

    async def original(request):
        admin(request)
        try:
            data = await request.json()
            order, field = data["id"], data["field"]
            if (type(order) is not int or not 0 <= order < 2**63 or not isinstance(field, str)
                    or field not in artwork.FIELDS | artwork.AUDIO_FIELDS | {"audio_a", "audio_b"}
                    or (order == 0 and field not in artwork.FIELDS)):
                raise ValueError
        except (KeyError, ValueError, TypeError):
            raise web.HTTPBadRequest(text="Неизвестный файл заказа.")
        key = issue({"original": (order, field)})
        return web.json_response({"key": key})

    async def pdf_part(request):
        admin(request)
        # api_security has already limited each part, even with chunked HTTP bodies.
        data = await request.read()
        kind = request.headers.get("X-Print-Kind")
        key = request.headers.get("X-Print-Key")
        offset = request.headers.get("X-Print-Offset")
        if kind not in PDF_NAMES or not data:
            raise web.HTTPBadRequest()
        if not key:
            if offset != "0" or not data.startswith(b"%PDF-"):
                raise web.HTTPBadRequest()
            if sum("file" in t for t in tickets.values()) >= 4:
                remove(next(k for k, t in tickets.items() if "file" in t))
            key = issue({"kind": kind, "file": tempfile.TemporaryFile(), "ready": False})
        item = tickets.get(key)
        if not item or item.get("kind") != kind or item["ready"] or offset != str(item["file"].tell()):
            raise web.HTTPConflict(text="Соберите PDF заново.")
        fp = item["file"]
        if fp.tell() + len(data) > MAX_PDF:
            remove(key)
            raise web.HTTPRequestEntityTooLarge(max_size=MAX_PDF, actual_size=int(offset) + len(data))
        try:
            fp.write(data)
            end = fp.tell()
            if request.headers.get("X-Print-Final") == "1":
                fp.seek(max(0, end - 32))
                if not fp.read().rstrip().endswith(b"%%EOF"):
                    remove(key)
                    raise web.HTTPBadRequest(text="Неполный PDF.")
                item["ready"] = True
                # Give the operator five full minutes after the last part.
                item["timer"].cancel()
                item["timer"] = asyncio.get_running_loop().call_later(TTL, remove, key)
        except OSError:
            remove(key)
            raise web.HTTPInsufficientStorage()
        return web.json_response({"key": key, "offset": end})

    async def landing(request):
        return web.FileResponse(Path(__file__).parent / "miniapp" / "download.html", headers={
            **HEADERS, "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; "
                                       "style-src 'unsafe-inline'; frame-ancestors 'none'; "
                                       "form-action 'self'; base-uri 'none'"})

    async def redeem(request):
        # The fragment is stripped by the landing page. Only a bounded form POST redeems it.
        if request.content_type != "application/x-www-form-urlencoded" or request.headers.get("Content-Encoding"):
            raise web.HTTPUnsupportedMediaType()
        body = await request.clone(client_max_size=128).post()
        key = body.get("key")
        item = tickets.get(key)
        if not item or not item.get("ready", True):
            raise web.HTTPGone(text=EXPIRED, headers=HEADERS)
        tickets.pop(key)
        item["timer"].cancel()
        if "original" in item:
            # Recheck the live order and file manifest at download time.
            return await serve_original(request, *item["original"])
        with item["file"] as fp:
            response = web.StreamResponse(headers={
                **HEADERS, "Content-Type": "application/pdf",
                "Content-Disposition": 'attachment; filename="' + PDF_NAMES[item["kind"]] + '"'})
            response.content_length = fp.tell()
            fp.seek(0)
            await response.prepare(request)
            while block := await asyncio.to_thread(fp.read, 256 * 1024):
                await response.write(block)
            await response.write_eof()
            return response

    async def cleanup(app):
        for key in list(tickets):
            remove(key)

    app.on_cleanup.append(cleanup)
    app.router.add_post("/api/order-download", original)
    app.router.add_post("/api/print-export", pdf_part)
    app.router.add_get("/download", landing)
    app.router.add_post("/download", redeem)
