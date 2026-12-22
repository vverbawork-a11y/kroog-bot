"""Short-lived, manager-authorized file downloads for Telegram Mini Apps."""
import asyncio
import os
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
    # Only the opaque grant and a generic file name go in the URL, never initData or customer data.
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
        if field in {"audio_a", "audio_b"}:
            ext = ".zip"
        else:
            # Resolve the actual extension from the order, not an arbitrary client-supplied name.
            response = await serve_original(request, order, field)
            ext = response.headers["Content-Disposition"].split(".")[-1].strip('"').lower()
            ext = "." + ext
            if ext not in artwork.EXTENSIONS | artwork.AUDIO_EXTENSIONS | {".m4a"}:
                raise web.HTTPBadRequest(text="Неизвестный формат.")
        name = "KROOG_" + field + ext
        key = issue({"original": (order, field), "name": name})
        return web.json_response({"key": key, "name": name})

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
                item["name"] = PDF_NAMES[kind]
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

    async def download_headers(request, response):
        # Applied before the first byte, including for streamed ZIPs.
        if request.match_info.route.name == "telegram-file":
            response.headers.update(HEADERS)
            response.headers["Access-Control-Allow-Origin"] = "https://web.telegram.org"
            response.headers["Access-Control-Expose-Headers"] = "Content-Disposition, Content-Length, Content-Range"
            if response.status in {200, 206}:
                response.headers["Content-Disposition"] = 'attachment; filename="' + request.match_info["name"] + '"'

    async def telegram_file(request):
        # Telegram validates an HTTPS file URL before opening the download dialog.
        # Metadata probes must not consume the grant. Allow retries, with a hard expiry.
        item = tickets.get(request.match_info["key"])
        if not item or item.get("name") != request.match_info["name"]:
            raise web.HTTPGone(text=EXPIRED, headers=HEADERS)
        if request.method == "OPTIONS":
            return web.Response(status=204, headers={"Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
                                                     "Access-Control-Allow-Headers": "Range"})
        if request.method == "GET" and "Range" not in request.headers:
            if item.get("reads", 0) >= 3:
                raise web.HTTPGone(text=EXPIRED, headers=HEADERS)
            item["reads"] = item.get("reads", 0) + 1
        if "original" in item:
            return await serve_original(request, *item["original"])
        # Duplicate the anonymous file's descriptor to keep in-flight transfers alive
        # past expiration. pread gives simultaneous range requests independent offsets.
        size = item["file"].tell()
        try:
            span = request.http_range
            start, end, _ = span.indices(size)
            if end <= start:
                raise ValueError
        except ValueError:
            raise web.HTTPRequestRangeNotSatisfiable(headers={"Content-Range": f"bytes */{size}"})
        partial = "Range" in request.headers
        response = web.StreamResponse(status=206 if partial else 200, headers={
            "Content-Type": "application/pdf", "Accept-Ranges": "bytes"})
        response.content_length = end - start
        if partial:
            response.headers["Content-Range"] = f"bytes {start}-{end-1}/{size}"
        with os.fdopen(os.dup(item["file"].fileno()), "rb") as fp:
            await response.prepare(request)
            if request.method != "HEAD":
                while start < end:
                    block = await asyncio.to_thread(os.pread, fp.fileno(), min(256 * 1024, end-start), start)
                    if not block:
                        raise ConnectionError("Print file ended early")
                    await response.write(block)
                    start += len(block)
            await response.write_eof()
        return response

    async def cleanup(app):
        for key in list(tickets):
            remove(key)

    app.on_cleanup.append(cleanup)
    app.on_response_prepare.append(download_headers)
    route = r"/download/{key:[a-zA-Z0-9_-]{43}}/{name:[A-Za-z0-9_.]+}"
    app.router.add_get(route, telegram_file, name="telegram-file")
    app.router.add_options(route, telegram_file)
    app.router.add_post("/api/order-download", original)
    app.router.add_post("/api/print-export", pdf_part)
    app.router.add_get("/download", landing)
    app.router.add_post("/download", redeem)
