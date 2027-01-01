"""Telegram Mini App: catalog, durable reservations and manager notifications."""
import asyncio
import gzip
from functools import lru_cache
import hashlib
import hmac
import json
import re
import logging
import os
import re
import sqlite3
import time
import uuid
from contextlib import closing, suppress
from pathlib import Path
from datetime import datetime, timezone
import shutil
from urllib.parse import parse_qsl, quote, urlsplit

from aiohttp import web

import account_links
import drafts
import artwork
import browser_downloads
import calculator as prices
import colours
import config
import database
import promotions
import promo_recipients
import profiles
import reservations
import verification
import cdek
import cdek_setup
import cdek_shipping
import ozon_delivery
import ozon_checkout
import print_labels
import delivery_balances
import recovery
import review_media
import postal_setup
import postal_checkout
import aiohttp
import numbering
import finance
import robopay
import yookassa_pay as yk
import npd_client
import receipts

ROOT = Path(__file__).resolve().parent
APP = ROOT / "miniapp"
PHOTOS = ROOT / "photos"
RELEASE = "2027-01-02-129"
REVIEW_BODY_LIMIT = 2000


CONSENT_VERSION = "2027-01-01-checkout"


def require_consent(data):
    if data.get("consent_version") != CONSENT_VERSION:
        raise web.HTTPBadRequest(text="Откройте актуальную форму и подтвердите согласие на обработку данных.")


def username_contact(data, request):
    if "web_guest" in request:
        from website import contact
        return contact(data)
    contact = data.get("contact")
    if not isinstance(contact, str) or not re.fullmatch(r"@?[A-Za-z][A-Za-z0-9_]{4,31}", contact.strip()):
        raise web.HTTPBadRequest(text="Укажите Telegram username (например, @username). Телефон не нужен.")
    return "@" + contact.strip().lstrip("@")


def setup():
    with closing(database.get_connection()) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS shop_orders (
            id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, request_id TEXT NOT NULL,
            color_id INTEGER NOT NULL, quantity INTEGER NOT NULL, details TEXT NOT NULL,
            cancelled INTEGER NOT NULL DEFAULT 0, notified INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(user_id, request_id))""")
        db.execute("""CREATE TABLE IF NOT EXISTS shop_inquiries (
            id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, color_id INTEGER NOT NULL,
            contact TEXT NOT NULL, request_id TEXT NOT NULL,
            notified INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, request_id))""")

        inquiry_columns = {r[1] for r in db.execute("PRAGMA table_info(shop_inquiries)")}
        if "arrival" not in inquiry_columns:
            db.execute("ALTER TABLE shop_inquiries ADD COLUMN arrival INTEGER")
        if "retry_at" not in inquiry_columns:
            db.execute("ALTER TABLE shop_inquiries ADD COLUMN retry_at INTEGER DEFAULT 0")
        if "consent_version" not in inquiry_columns:
            db.execute("ALTER TABLE shop_inquiries ADD COLUMN consent_version TEXT")
        if "deleted_at" not in inquiry_columns:
            db.execute("ALTER TABLE shop_inquiries ADD COLUMN deleted_at INTEGER")
        if "arrival" not in inquiry_columns:
            # Import only still-waiting requests that identify a verified channel.
            secret=os.getenv("KROOG_WEB_SECRET","").encode()
            seen=set()
            for q in db.execute("""SELECT q.* FROM shop_inquiries q JOIN catalog_colors c ON q.color_id=c.id
                    WHERE c.stock=0 AND q.deleted_at IS NULL AND q.consent_version IS NOT NULL
                    AND q.created_at>datetime('now','-90 days') ORDER BY q.id DESC""").fetchall():
                key=(q["user_id"],q["color_id"])
                if key in seen:
                    continue
                verified_mail=(len(secret)>=32 and q["user_id"]==-(1<<61)-int(
                    verification.digest(secret,"email:"+q["contact"].lower())[:15],16))
                if q["user_id"]>0 or verified_mail:
                    db.execute("UPDATE shop_inquiries SET arrival=0 WHERE id=?",(q["id"],))
                    seen.add(key)
        columns = {row[1] for row in db.execute("PRAGMA table_info(shop_orders)")}
        for name, declaration in (("pickup","INTEGER NOT NULL DEFAULT 0"), ("paid_at", "INTEGER"), ("expires_at", "INTEGER"),
                                  ("deferred_at", "INTEGER"), ("cancel_reason", "TEXT"), ("cancelled_at", "INTEGER"),
                                  ("completed_at", "INTEGER"), ("materials_erased_at", "INTEGER"),
                                  ("personal_erased_at", "INTEGER"), ("privacy_hold", "INTEGER NOT NULL DEFAULT 0")):
            if name not in columns:
                db.execute(f"ALTER TABLE shop_orders ADD COLUMN {name} {declaration}")
        ozon_checkout.setup(db)
        print_labels.setup(db)
        profiles.setup(db)
        reservations.setup(db)
        account_links.setup(db)
        drafts.setup(db)
        db.execute("""CREATE TABLE IF NOT EXISTS reviews (
            order_id INTEGER PRIMARY KEY, state TEXT NOT NULL, name TEXT, body TEXT,
            rating INTEGER, submitted INTEGER, promo_id INTEGER, sent INTEGER DEFAULT 0,
            attempt INTEGER DEFAULT 0)""")
        db.execute("""CREATE TABLE IF NOT EXISTS review_photos (
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, image BLOB NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS photos_by_review ON review_photos(order_id)")
        review_media.setup(db)
        db.execute("""CREATE TABLE IF NOT EXISTS review_replies (
            order_id INTEGER PRIMARY KEY, body TEXT NOT NULL, created INTEGER NOT NULL,
            updated INTEGER NOT NULL, revision TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS shop_delivery (
            order_id INTEGER PRIMARY KEY, requested_at INTEGER NOT NULL,
            request_rev INTEGER NOT NULL DEFAULT 1, request_sent INTEGER NOT NULL DEFAULT 0,
            request_attempt INTEGER NOT NULL DEFAULT 0, fields TEXT,
            consent_version TEXT, submitted_at INTEGER,
            revision INTEGER NOT NULL DEFAULT 0, notice_sent INTEGER NOT NULL DEFAULT 0,
            notice_attempt INTEGER NOT NULL DEFAULT 0
        )""")
        # Old cancellations had no timestamp. Use known expiry or start a fresh grace period.
        db.execute("UPDATE shop_orders SET cancelled_at=CASE WHEN cancel_reason='expired' AND expires_at IS NOT NULL "
                   "THEN expires_at ELSE ? END WHERE cancelled=1 AND cancelled_at IS NULL", (int(time.time()),))
        db.execute("""CREATE TABLE IF NOT EXISTS privacy_events (
            id INTEGER PRIMARY KEY, happened_at INTEGER NOT NULL, kind TEXT NOT NULL,
            record_id INTEGER NOT NULL, subject_id INTEGER, categories TEXT NOT NULL,
            reason TEXT NOT NULL, method TEXT NOT NULL DEFAULT 'sqlite_and_local_files')""")
        # Existing orders deliberately retain NULL deadlines: payment history
        # was not tracked before this release, so auto-cancelling them is unsafe.
        db.execute("CREATE INDEX IF NOT EXISTS orders_expiry ON shop_orders(expires_at) "
                   "WHERE cancelled=0 AND paid_at IS NULL")
        promotions.setup(db)
        promo_recipients.setup(db)
        db.execute("UPDATE promotions SET expires_at=? WHERE user_id IS NOT NULL AND expires_at IS NULL",
                   (int(time.time())+90*86400,))
        db.execute("""CREATE TABLE IF NOT EXISTS api_limits (
            user_id INTEGER NOT NULL, bucket TEXT NOT NULL, started INTEGER NOT NULL,
            count INTEGER NOT NULL, PRIMARY KEY(user_id,bucket))""")
        db.execute("CREATE INDEX IF NOT EXISTS api_limits_started ON api_limits(started)")
        db.execute("CREATE TABLE IF NOT EXISTS web_code_sends(sent_at REAL NOT NULL)")
        numbering.setup(db)
        numbering.assign_completed(db)
        finance.setup(db)
        robopay.setup(db)
        yk.setup(db)
        reservations.install_holds(db)
        numbering.install_production(db)
        receipts.setup(db)
        import receipt_device
        receipt_device.setup(db)
        cdek.setup(db)
        cdek_shipping.setup(db)
        db.execute("""DELETE FROM reviews WHERE state='invited' AND order_id IN (
            SELECT a.id FROM live_orders a JOIN live_orders b ON a.user_id=b.user_id
            JOIN reviews r ON b.id=r.order_id WHERE r.submitted IS NOT NULL)""")


def expire_orders(db, now=None):
    """Caller owns BEGIN IMMEDIATE; stock/promo release is exactly once."""
    now = int(time.time()) if now is None else now
    rows = db.execute("SELECT * FROM live_orders "
                      "WHERE cancelled=0 AND paid_at IS NULL AND expires_at <= ? "
                      "AND NOT EXISTS (SELECT 1 FROM yk_invoice y WHERE y.ref=live_orders.id "
                      "AND y.state IN ('creating','pending','review'))", (now,)).fetchall()
    for row in rows:
        reason = "expired" if json.loads(row["details"]).get("reserved",True) else "unreserved"
        reservations.close(db,row,reason,now)
    return len(rows)


DAY = 86400
FINANCIAL_FIELDS = {
    "color", "sleeve", "label", "rush", "rpm", "unit_price", "per_piece",
    "quantity", "urgent", "subtotal", "percent", "discount_rub", "total",
    "carrier", "cdek_fee", "oz_fee", "oz_days", "oz_insurance",
    "volume_percent", "promo_code", "promo_percent", "promo_applied", "discount_source",
    "consent_version", "offer_at_request", "items", "reserved", "reserve_hours"
}
MATERIAL_FIELDS = {"files", "audio_link", "tracklist_a", "tracklist_b", "comment", "extra_contact"}


def three_years_ago(now):
    value = datetime.fromtimestamp(now, timezone.utc)
    try:
        return int(value.replace(year=value.year-3).timestamp())
    except ValueError:  # February 29
        return int(value.replace(year=value.year-3, day=28).timestamp())


def privacy_event(db, now, kind, record_id, subject_id, categories, reason, method="sqlite"):
    # Restricted evidence record; no username, phone, filenames, or message content.
    db.execute("INSERT INTO privacy_events(happened_at,kind,record_id,subject_id,categories,reason,method) "
               "VALUES(?,?,?,?,?,?,?)", (now,kind,record_id,subject_id,categories,reason,method))


def erase_materials(db, row, now, reason):
    if row["materials_erased_at"] is not None:
        return
    details = json.loads(row["details"])
    folder = artwork.directory() / str(row["id"])
    if folder.is_symlink():
        raise ValueError("Unexpected artwork symlink")
    had_materials = folder.exists() or any(details.get(k) for k in MATERIAL_FIELDS)
    if folder.exists():
        shutil.rmtree(folder)  # fail and retry instead of falsely confirming deletion
    for key in MATERIAL_FIELDS:
        details.pop(key, None)
    db.execute("UPDATE shop_orders SET details=?,materials_erased_at=? WHERE id=?",
               (json.dumps(details,ensure_ascii=False),now,row["id"]))
    if had_materials:
        privacy_event(db,now,"order",row["id"],row["user_id"],"order_materials",reason,"sqlite_and_local_files")


def erase_order_personal(db, row, now, reason):
    if row["personal_erased_at"] is not None:
        return
    erase_materials(db,row,now,reason)
    erase_delivery(db,row,now,reason)
    review_media.remove(db, row["id"])
    db.execute("DELETE FROM fiscal_receipts WHERE ref=?", (row["id"],))
    db.execute("DELETE FROM order_progress WHERE order_id=?", (row["id"],))
    db.execute("DELETE FROM label_prints WHERE ref=?", (row["id"],))
    db.execute("DELETE FROM reviews WHERE order_id=?", (row["id"],))
    details = json.loads(row["details"])
    financial = {k:v for k,v in details.items() if k in FINANCIAL_FIELDS}
    # Negative, per-order identifiers preserve unique constraints and promo use totals,
    # without linking different orders to the same customer.
    db.execute("UPDATE promotion_uses SET user_id=? WHERE order_id=?", (-row["id"],row["id"]))
    db.execute("UPDATE shop_orders SET user_id=?,request_id=?,details=?,personal_erased_at=? WHERE id=?",
               (-row["id"],str(uuid.uuid4()),json.dumps(financial,ensure_ascii=False),now,row["id"]))
    privacy_event(db,now,"order",row["id"],row["user_id"],"contact_identity_and_other_nonfinancial_fields",reason)


def erase_inquiry_contact(db, row, now, reason):
    if row["deleted_at"] is not None:
        return
    db.execute("UPDATE shop_inquiries SET contact='',deleted_at=?,notified=1 WHERE id=?", (now,row["id"]))
    privacy_event(db,now,"inquiry",row["id"],row["user_id"],"contact",reason)


def sweep_privacy(now=None):
    """Automatic retention; no changes to stock, order totals, or payment history."""
    now = int(time.time()) if now is None else now
    cutoff = three_years_ago(now)
    with closing(database.get_connection()) as db, db:
        db.execute("PRAGMA secure_delete=ON")
        db.execute("BEGIN IMMEDIATE")
        artwork.expire_uploads(now)
        review_media.cleanup(db,now)
        drafts.cleanup(db,now)
        db.execute("DELETE FROM api_limits WHERE started <= ?", (now-DAY,))
        db.execute("DELETE FROM web_code_sends WHERE sent_at<=?", (now-DAY,))
        db.execute("DELETE FROM telegram_link_requests WHERE expires<=?",(now,))
        db.execute("DELETE FROM buyer_codes WHERE until_ts<=?",(now,))
        db.execute("DELETE FROM promo_handles WHERE seen<?", (now-promo_recipients.HANDLE_LIFETIME,))
        for table in ("web_captcha","web_challenges"):
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
                db.execute(f"DELETE FROM {table} WHERE expires<=?",(now,))
        inquiries = db.execute("SELECT * FROM shop_inquiries WHERE deleted_at IS NULL "
                               "AND strftime('%s',created_at)+0 <= ?", (now-90*DAY,)).fetchall()
        for row in inquiries:
            erase_inquiry_contact(db,row,now,"inquiry_90_days")
        rows = db.execute("SELECT * FROM shop_inquiries WHERE deleted_at <= ? AND (user_id>0 OR user_id<=-2305843009213693952)",
                          (now-DAY,)).fetchall()
        for row in rows:
            db.execute("UPDATE shop_inquiries SET user_id=?,request_id=? WHERE id=?",
                       (-row["id"],str(uuid.uuid4()),row["id"]))
            privacy_event(db,now,"inquiry",row["id"],row["user_id"],"technical_identity","inquiry_dedupe_expired")
        terminal = db.execute("SELECT * FROM shop_orders WHERE privacy_hold=0 AND personal_erased_at IS NULL "
                              "AND (cancelled=1 OR completed_at IS NOT NULL)").fetchall()
        for row in terminal:
            ended = row["cancelled_at"] if row["cancelled"] else row["completed_at"]
            if ended is None:
                continue
            cutoff_personal = now-30*DAY if row["cancelled"] and row["paid_at"] is None else cutoff
            if ended <= cutoff_personal:
                erase_order_personal(db,row,now,"order_retention_expired")
            elif ended <= now-30*DAY:
                erase_materials(db,row,now,"materials_30_days")
        for row in db.execute("""SELECT o.* FROM shop_orders o JOIN oz_shipping s ON s.ref=o.id
                WHERE o.privacy_hold=0 AND (o.cancelled=1 OR o.completed_at<=?)""",(now-30*DAY,)).fetchall():
            erase_delivery(db,row,now,"delivery_retention")
        delivery_rows = db.execute("SELECT o.* FROM shop_orders o JOIN shop_delivery d ON d.order_id=o.id "
                                   "WHERE o.privacy_hold=0 AND (o.personal_erased_at IS NOT NULL OR o.cancelled=1 "
                                   "OR o.completed_at<=?)", (now-30*DAY,)).fetchall()
        for row in delivery_rows:
            erase_delivery(db,row,now,"delivery_retention")
        db.execute("""UPDATE shop_orders SET details=json_remove(details,'$.cdek_point')
                   WHERE privacy_hold=0 AND cancelled=1 AND json_valid(details)
                   AND details LIKE '%"cdek_point"%'""")
        # Remove recipient IDs from expired/deleted personal promo codes without
        # ever turning a personal promo into an active public promo.
        targets = db.execute("SELECT id,user_id FROM promotions WHERE user_id IS NOT NULL AND "
                             "(deleted_at IS NOT NULL OR expires_at<=?)", (now,)).fetchall()
        for row in targets:
            db.execute("""UPDATE promotions SET active=0,user_id=NULL,recipient_label=NULL,
                          recipient_claim=NULL,web_recipient=NULL,notice_pending=0 WHERE id=?""",(row["id"],))
            privacy_event(db,now,"promotion",row["id"],row["user_id"],"recipient_identity","promotion_ended")
        db.execute("DELETE FROM privacy_events WHERE happened_at < ?", (cutoff,))


async def privacy_worker(app):
    async def run():
        while True:
            try:
                sweep_privacy()
            except Exception as exc:
                logging.error("Privacy sweep failed (%s); retrying", type(exc).__name__)
            await asyncio.sleep(300)
    task = asyncio.create_task(run())
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


def sweep_expired_orders():
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        return expire_orders(db)


async def reservation_worker(app):
    async def run():
        while True:
            try:
                sweep_expired_orders()
            except Exception:
                logging.exception("Could not expire reservations; retrying")
            await asyncio.sleep(30)
    task = asyncio.create_task(run())
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


def identity(request):
    if "web_guest" in request:
        return {"id": request["web_guest"], "first_name": "Гость"}
    try:
        pairs = parse_qsl(request.headers.get("X-Telegram-Init-Data", ""), strict_parsing=True)
        fields = dict(pairs)
        if len(pairs) != len(fields) or not config.BOT_TOKEN:
            raise ValueError
        given = fields.pop("hash")
        signed = "\n".join(f"{key}={fields[key]}" for key in sorted(fields))
        key = hmac.digest(b"WebAppData", config.BOT_TOKEN.encode(), "sha256")
        expected = hmac.new(key, signed.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, given) or not -30 <= time.time()-int(fields["auth_date"]) <= 86400:
            raise ValueError
        user = json.loads(fields["user"])
        if type(user["id"]) is not int or user["id"] <= 0:
            raise ValueError
        request["telegram_signed_at"] = int(fields["auth_date"])
        return user
    except (ValueError, KeyError, TypeError):
        raise web.HTTPUnauthorized(text="Откройте приложение заново из Telegram.")


def is_manager(request):
    if isinstance(request,web.Request) and "web_guest" in request:
        return request.get("web_manager") is True
    return config.ADMIN_ID > 0 and identity(request)["id"] == config.ADMIN_ID


def admin(request):
    if not is_manager(request):
        raise web.HTTPForbidden(text="Только для менеджера.")


def limit_requests(user_id, bucket, maximum, seconds=60):
    # Counters are shared across restarts and workers.
    now = int(time.time())
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM api_limits WHERE started < ?", (now - 86400,))
        return take_limit(db, user_id, bucket, maximum, seconds, now)


def take_limit(db, user_id, bucket, maximum, seconds, now, *, check_only=False):
    """Count inside the caller's write transaction."""
    row = db.execute("SELECT started,count FROM api_limits WHERE user_id=? AND bucket=?",
                     (user_id, bucket)).fetchone()
    if row and now - row["started"] < seconds:
        if row["count"] >= maximum:
            raise web.HTTPTooManyRequests(
                text="Слишком много запросов. Попробуйте через минуту.",
                headers={"Retry-After": str(max(1, seconds - (now - row["started"])))})
        if check_only:
            return
        db.execute("UPDATE api_limits SET count=count+1 WHERE user_id=? AND bucket=?",
                   (user_id, bucket))
        return row["count"] + 1
    elif not check_only:
        db.execute("INSERT OR REPLACE INTO api_limits VALUES(?,?,?,1)",
                   (user_id, bucket, now))
        return 1


@web.middleware
async def api_security(request, handler):
    if request.path.startswith("/api/"):
        try:
            if request.path != "/api/release":
                user = identity(request)
                if request.method == "POST":
                    if request.path == "/api/print-export":
                        admin(request)
                        if request.content_type != "application/octet-stream" or request.headers.get("Content-Encoding"):
                            raise web.HTTPUnsupportedMediaType()
                        limit_requests(user["id"], "print-export", 600)
                    elif request.path in ("/api/drafts/save","/api/drafts/remove"):
                        limit_requests(user["id"],"draft-writes",150)
                    elif request.path.startswith("/api/review-upload/"):
                        if request.content_type != "application/octet-stream" or request.headers.get("Content-Encoding"):
                            raise web.HTTPUnsupportedMediaType()
                        limit_requests(user["id"], "review-media", 400, 600)
                    elif request.path == "/api/drafts/file":
                        if request.content_type != "application/octet-stream" or request.headers.get("Content-Encoding"):
                            raise web.HTTPUnsupportedMediaType()
                    elif request.path == "/api/order-upload":
                        if request.content_type != "application/octet-stream" or request.headers.get("Content-Encoding"):
                            raise web.HTTPUnsupportedMediaType()
                        if request.headers.get("X-Upload-Start") == "1":
                            limit_requests(user["id"], "upload-start", 10, 600)
                    elif request.path.endswith("/cdek") or request.path in ("/api/cdek/buyer","/api/ozon/setup","/api/ozon/buyer","/api/postal/buyer"):
                        limit_requests(user["id"],"cdek-map",240)
                    else:
                        maximum = 10 if request.path in {"/api/orders", "/api/inquiries"} else 60
                        limit_requests(user["id"], request.path if request.path in {
                            "/api/orders", "/api/inquiries", "/api/quote"} else "admin", maximum)
                    if request.content_type == "multipart/form-data":
                        if request.path != "/api/orders":
                            raise web.HTTPUnsupportedMediaType()
                        # The streaming reader enforces each field's budget separately.
                        request = request.clone(client_max_size=2 * artwork.MAX_LABEL +
                            2 * artwork.MAX_SLEEVE + artwork.MAX_AUDIO + 1024 * 1024)
                    else:
                        # Reading here enforces a small JSON/form limit even for chunked bodies.
                        limit = 8500000 if re.fullmatch(r"/api/reviews/[0-9]+", request.path) else artwork.MAX_PAYLOAD
                        if request.path in ("/api/cdek/setup", "/api/delivery-balances", "/api/mail/setup", "/api/npd", "/api/checkout"):
                            limit = 4096
                        if request.path in ("/api/drafts/save","/api/drafts/remove"):
                            limit = 128*1024
                        if request.path in ("/api/order-upload", "/api/print-export","/api/drafts/file") or request.path.startswith("/api/review-upload/"):
                            limit = artwork.MAX_CHUNK + 1
                        if request.path == "/api/orders" and request.content_type == "application/json":
                            limit = artwork.MAX_PAYLOAD + artwork.MAX_MANIFEST + artwork.NOTE_BYTES
                        request = request.clone(client_max_size=limit)
                        request["body_size"] = len(await request.read())
            response = await handler(request)
        except web.HTTPException as error:
            error.headers["Cache-Control"] = "private, no-store"
            error.headers["X-Content-Type-Options"] = "nosniff"
            raise
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response
    return await handler(request)


def photo(name):
    key = name.lower().replace("ё","е").replace("«","").replace("»","").replace(" ","_")
    for path in PHOTOS.glob("*.jpg"):
        if path.stem.lower() == key:
            return "/photos/" + quote(path.name)
    return None


def manager_telegram_url():
    """Use configured manager handle, or link to that same admin by Telegram ID."""
    handle = (config.MANAGER_USERNAME or "").strip().removeprefix("@")
    if re.fullmatch(r"[A-Za-z0-9_]{5,32}", handle):
        return "https://t.me/" + handle
    return f"tg://user?id={config.ADMIN_ID}" if config.ADMIN_ID > 0 else None


async def catalog(request):
    user = identity(request)
    owner = is_manager(request)
    sweep_expired_orders()
    rows = database.get_all_colors()
    products = []
    for row in rows:
        name = row["name"]
        # Legacy duplicate of Ночной переливающийся. Preserve the existing DB
        # entry for historical order ids, but never list it as a product.
        if name in {"Русалка", "Фиолетовый дымчатый", "Лиловый марбл"}:
            continue
        standard = name in colours.BY_NAME
        # Older colours stay available if present, but unknown old zero-stock
        # placeholder entries do not clutter the supplier catalogue.
        if not standard and not (owner or row["stock"] > 0):
            continue
        meta = colours.record(name, bool(row["is_black"]))
        products.append(dict(
            row, photo=photo(name) if meta["atlas"] is None else None,
            atlas=meta["atlas"], price=meta["price"]
        ))
    colours.display_order(products)
    with closing(database.get_connection()) as db, db:
        promo_recipients.remember_launch(db,request,user)
        codes = profiles.active_codes(db, user["id"])
        shared = bool(account_links.shared(db,user["id"]))
        linked = account_links.partner(db,user["id"]) is not None
        finance_access = finance.permitted(request,db)
        rk_test=False
        online=yk.ready(db)
        checkout=yk.status(db) if owner else None
        rk_mode,rk_status=robopay.settings()
        if owner and rk_mode=="test":
            last=db.execute("SELECT state FROM rk_invoice WHERE ref IS NULL AND retired_ref IS NULL ORDER BY deadline DESC LIMIT 1").fetchone()
            rk_test=last[0] if last else "ready"
    return web.json_response({
        "online_payment":online, "checkout":checkout, "rk_status":rk_status if owner else None,
        "cdek_available":cdek_setup.path().is_file(), "postal_available":postal_checkout.connected(), "ozon_available":ozon_checkout.ready(), "rk_test":rk_test, "linked":linked, "shared":shared, "draft_space":drafts.space(request,user["id"]), "email_verified": "limit_owner" in request, "codes": codes, "finance": finance_access, "admin": owner, "channel": config.CHANNEL_URL,
        "contact": "@"+user["username"] if user.get("username") else "",
        "manager_url": manager_telegram_url(),
        "colors": products,
        "sleeve": prices.PRICE_ENVELOPE, "label": prices.PRICE_LABEL,
        "rush": prices.URGENT_SURCHARGE_PERCENT,
        "discounts": [[n, prices.discount_percent(n)] for n in (25,10)]
    })


async def payload(request):
    try:
        data = await request.json()
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (ValueError, TypeError):
        raise web.HTTPBadRequest(text="Не удалось прочитать заявку.")


def number(data, key, minimum):
    n = data.get(key)
    if type(n) is not int or not minimum <= n <= 1000000:
        raise web.HTTPBadRequest(text="Проверьте количество.")
    return n


def order_totals(db, data, user_id, owner=None):
    if any(type(data.get(k)) is not bool for k in ("sleeve", "label", "rush")):
        raise web.HTTPBadRequest(text="Проверьте параметры заказа.")
    color, totals = reservations.composition(db,data,number)
    totals.update(reservations.policy(db,owner or user_id,totals["quantity"]))
    promo = None
    value = data.get("promo_code", "")
    if not isinstance(value, str):
        raise web.HTTPBadRequest(text="Можно применить только один промокод.")
    if value.strip():
        try:
            promo = promotions.validate(db, value, user_id)
        except promotions.PromoError as error:
            raise web.HTTPBadRequest(text=str(error))
        totals = promotions.discount(totals, promo)
    return color, totals, promo


async def quote_order(request):
    user = identity(request)
    data = await payload(request)
    sweep_expired_orders()
    with closing(database.get_connection()) as db:
        _, totals, _ = order_totals(db, data, user["id"],request.get("limit_owner"))
    return web.json_response(totals, headers={"Cache-Control": "no-store"})


async def available_promos(request):
    user = identity(request)
    with closing(database.get_connection()) as db, db:
        promo_recipients.remember_launch(db,request,user)
        return web.json_response({"codes": profiles.active_codes(db, user["id"]),
                                  "shared":bool(account_links.shared(db,user["id"])), "linked":account_links.partner(db,user["id"]) is not None},
                                 headers={"Cache-Control": "private, no-store"})


async def add_site_promo(request):
    if "web_guest" not in request or "limit_owner" not in request:
        raise web.HTTPForbidden(text="Для получения промокода войдите по почте.")
    uid=identity(request)["id"]
    limit_requests(uid,"site-promo",12,600)
    data=await payload(request)
    try:
        with closing(database.get_connection()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            promo=promotions.accept_site_pass(db,data.get("token"),uid)
            return web.json_response({"code":promo["code"],"codes":profiles.active_codes(db,uid)},
                                     headers={"Cache-Control":"private, no-store"})
    except promotions.PromoError as error:
        raise web.HTTPBadRequest(text=str(error))


async def manage_promos(request):
    admin(request)
    created = None
    with closing(database.get_connection()) as db, db:
        if request.method == "POST":
            data = await payload(request)
            if "id" in request.match_info:
                promo_id = int(request.match_info["id"])
                if data == {"delete": True}:
                    # Hide the removed code permanently without deleting usage
                    # records or altering historical order totals.
                    if not promotions.delete(db, promo_id):
                        raise web.HTTPNotFound(text="Промокод не найден.")
                elif "delete" not in data and type(data.get("active")) is bool and len(data) == 1:
                    result = db.execute(
                        "UPDATE promotions SET active=? WHERE id=? AND deleted_at IS NULL",
                        (int(data["active"]), promo_id))
                    if not result.rowcount:
                        raise web.HTTPNotFound(text="Промокод не найден.")
                else:
                    raise web.HTTPBadRequest(text="Укажите статус промокода или его удаление.")
            else:
                try:
                    recipient = None
                    if request.path == "/api/promos/recipient" or "recipient" in data or "recipient_key" in data:
                        recipient = await promo_recipients.resolve(db, request, data.get("recipient"))
                        if request.path == "/api/promos/recipient":
                            return web.json_response(recipient.public(), headers={"Cache-Control": "private, no-store"})
                        if data.get("recipient_key") != recipient.key:
                            raise web.HTTPConflict(text="Получатель изменился. Проверьте его ещё раз.")
                    created = promotions.create(db, data, recipient=recipient)
                except promotions.PromoError as error:
                    raise web.HTTPBadRequest(text=str(error))
                except sqlite3.IntegrityError:
                    raise web.HTTPConflict(text="Промокод с таким названием уже существует.")
        rows = db.execute("""SELECT p.*, (SELECT COUNT(*) FROM promotion_uses u
            WHERE u.promo_id=p.id AND u.released=0) AS used
            FROM promotions p WHERE p.deleted_at IS NULL ORDER BY p.id DESC""").fetchall()
        result = [dict(row) for row in rows]
        for promo in result:
            promo.pop("web_recipient")
            promo.pop("notice_pending")
            promo["pending"] = (promo.pop("recipient_claim") or "").split(":")[0]
            if (promo["user_id"] or 0) < 0:
                promo["user_id"] = str(promo["user_id"])
    response = {"promos": result}
    if created:
        promo = next(r for r in rows if r["id"] == created)
        if (promo["user_id"] or 0) > 0:
            response["telegram_sent"] = await promo_recipients.notify(request.app.get(promo_recipients.BOT), promo)
    return web.json_response(response, headers={"Cache-Control": "private, no-store"})


async def upload_part(request):
    if not config.ADMIN_ID:
        raise web.HTTPServiceUnavailable(text="Приём заказов временно закрыт.")
    owner = identity(request)["id"]
    body = await request.read()
    full = len(body) == artwork.MAX_CHUNK
    maximum = artwork.FULL_CHUNK_BUDGET if full else 360
    bucket = "upload-block" if full else "order-upload"
    if "web_upload_ip" in request:
        limit_requests(request["web_upload_ip"], "website-" + bucket, maximum * 2, 600)
    limit_requests(owner, bucket, maximum, 600)
    offset = artwork.append_chunk(owner, request.headers, body)
    return web.json_response({"offset": offset})


def order_notes(data, *, is_web):
    comment, contact = data.get("comment", ""), data.get("extra_contact", "")
    if (not isinstance(comment, str) or len(comment) > 5000 or
            re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", comment)):
        raise web.HTTPBadRequest(text="Комментарий к заказу должен содержать не более 5000 символов.")
    if not isinstance(contact, str) or len(contact) > (64 if is_web else 254):
        raise web.HTTPBadRequest(text="Проверьте дополнительный контакт.")
    result = {}
    if comment.strip():
        result["comment"] = comment.strip()
    contact = contact.strip()
    if contact:
        phone = re.sub(r"[ ()-]", "", contact)
        if len(contact) <= 64 and re.fullmatch(r"\+?[0-9]{7,15}", phone):
            result["extra_contact"] = "+7" + phone[1:] if phone.startswith("8") and len(phone)==11 else phone
        elif is_web:
            username = re.fullmatch(r"(?:@|(?:https://)?t\.me/)?([A-Za-z][A-Za-z0-9_]{4,31})/?", contact)
            if not username:
                raise web.HTTPBadRequest(text="Укажите @username в Telegram или телефон с кодом страны.")
            result["extra_contact"] = "@" + username[1]
        else:
            from website import contact as email_contact
            result["extra_contact"] = email_contact({"contact": contact})
    return result


async def place(request):
    user = identity(request)
    if not config.ADMIN_ID:
        raise web.HTTPServiceUnavailable(text="Приём заказов временно закрыт.")
    data, files, stage = await artwork.receive(request, user["id"])
    saved = None
    committed = False
    try:
        require_consent(data)
        notes = order_notes(data, is_web="web_guest" in request)
        artwork.apply_crops(data, files)
        if any(type(data.get(k)) is not bool for k in ("sleeve", "label", "rush")):
            raise web.HTTPBadRequest(text="Проверьте параметры заказа.")
        if any(files.get(k) for k in ("sleeve_front", "sleeve_back")) and not data["sleeve"]:
            raise web.HTTPBadRequest(text="Включите печать конверта для приложенных макетов.")
        if any(files.get(k) for k in ("label_a", "label_b")) and not data["label"]:
            raise web.HTTPBadRequest(text="Включите печать яблока для приложенных макетов.")
        if data.get("window_sleeve","white") not in ("black","white"):
            raise web.HTTPBadRequest(text="Выберите белый или чёрный конверт.")
        contact = username_contact(data, request)
        if "web_guest" in request and not request["email_matches"](contact):
            raise web.HTTPForbidden(text="Подтвердите почту, указанную в заказе.")
        # Music plan is optional for compatibility with existing orders.
        rpm = data.get("rpm", 33)
        if type(rpm) is not int or rpm not in (33, 45):
            raise web.HTTPBadRequest(text="Выберите скорость 33⅓ или 45 RPM.")
        if artwork.AUDIO_FIELDS.intersection(files):
            timing = await asyncio.to_thread(artwork.measure_sides, files, stage, profiles.LIMITS[rpm], data)
            data.update(timing)
        durations = profiles.durations(data, rpm)
        tracklists = {}
        for side in ("a", "b"):
            raw = data.get("tracks_" + side, "")
            if not isinstance(raw, str) or len(raw) > 1000:
                raise web.HTTPBadRequest(text="Слишком длинный треклист.")
            lines = [line.strip() for line in raw.splitlines() if line.strip()]
            if len(lines) > 30:
                raise web.HTTPBadRequest(text="Не больше 30 треков на сторону.")
            tracklists[side] = [
                f"{side.upper()}{i+1} — {line}" for i, line in enumerate(lines)
            ]
        audio_link = data.get("audio_link", "")
        if not isinstance(audio_link, str) or len(audio_link) > 800:
            raise web.HTTPBadRequest(text="Некорректная ссылка на аудио.")
        audio_link = audio_link.strip()
        if audio_link:
            parsed = urlsplit(audio_link)
            if parsed.scheme != "https" or not parsed.hostname:
                raise web.HTTPBadRequest(text="Ссылка на аудио должна начинаться с https://")
        try:
            request_id = str(uuid.UUID(str(data.get("request_id"))))
        except (ValueError, TypeError):
            raise web.HTTPBadRequest(text="Откройте форму заново.")
        with closing(database.get_connection()) as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                expire_orders(db)
                old = db.execute(
                    "SELECT * FROM live_orders WHERE user_id=? AND request_id=?",
                    (user["id"], request_id)
                ).fetchone()
                if old:
                    db.rollback()
                    return web.json_response(reservations.receipt(old))
                color, totals, promo = order_totals(db, data, user["id"],request.get("limit_owner"))
                pickup = data.get("carrier") == "pickup"
                payment = data.get("pickup_payment")
                if payment is not None:
                    if not pickup or payment not in ("online","cash"):
                        raise web.HTTPBadRequest(text="Проверьте способ оплаты самовывоза.")
                    if payment=="online" and (not yk.ready(db) or not totals["reserved"] or not totals["total"]):
                        raise web.HTTPConflict(text="Оплата по ссылке недоступна. Проверьте способ оплаты самовывоза.")
                if pickup and any(data.get(k) for k in ("oz_quote","cdek_point","cdek_quote")):
                    raise web.HTTPBadRequest(text="Выберите один способ получения.")
                oz_token = None if pickup else ozon_checkout.attach(data,totals,user["id"])
                cdek_shipping.attach(data, totals, user["id"])
                qty, color_id = totals["quantity"], color["id"]
                if "expected_total" in data and data["expected_total"] != totals["total"]:
                    raise web.HTTPConflict(text="Цена изменилась. Проверьте новую сумму.")
                if "reserve_hours" in data and data["reserve_hours"] != totals["reserve_hours"]:
                    raise web.HTTPConflict(text="Условия резерва изменились. Проверьте их и повторите оформление.")
                deadline = int(time.time()) + (totals["reserve_hours"] or 24)*3600
                details = dict(
                    offer_at_request="2026-12-22-v5", consent_version=CONSENT_VERSION, color=color["name"], contact=contact.strip(), user_id=user["id"],
                    sleeve=data["sleeve"], label=data["label"], rush=data["rush"],
                    window_sleeve=None if data["sleeve"] else data.get("window_sleeve","white"),
                    files=files, rpm=rpm, durations=durations, tracklist_a=tracklists["a"],
                    tracklist_b=tracklists["b"], audio_link=audio_link, **notes, **totals
                )
                if data.get("cdek_point"):
                    if oz_token or data.get("carrier","cdek")!="cdek":
                        raise web.HTTPBadRequest(text="Выберите одну службу доставки.")
                    point=cdek_shipping.check_point(data["cdek_point"],cdek.boxes(qty),prepaid=bool(details.get("cdek_fee")))
                    details["cdek_point"]={k:point[k] for k in ("code","address","city")}
                if pickup:
                    details["carrier"]="pickup"
                    if payment:
                        details["pickup_payment"]=payment
                if "limit_owner" in request:
                    details["reserve_owner"] = request["limit_owner"]
                if totals["reserved"]:
                    reservations.take(db,totals["items"])
                order = db.execute(
                    "INSERT INTO shop_orders(user_id,request_id,color_id,quantity,details,expires_at,pickup) VALUES(?,?,?,?,?,?,?)",
                    (user["id"], request_id, color_id, qty, json.dumps(details, ensure_ascii=False),
                     deadline,int(pickup))
                )
                if promo and totals.get("promo_applied"):
                    db.execute("INSERT INTO promotion_uses(promo_id,order_id,user_id) VALUES(?,?,?)",
                               (promo["id"], order.lastrowid, user["id"]))
                ozon_checkout.store(db,order.lastrowid,oz_token)
                saved = artwork.finalize(stage, order.lastrowid, files)
                db.commit()
                committed = True
                return web.json_response(dict(id=order.lastrowid,reserved=totals["reserved"],expires_at=deadline), status=201)
            except Exception:
                db.rollback()
                raise
    finally:
        artwork.discard(stage)
        if not committed and saved:
            artwork.discard(saved)


async def inquiry(request):
    """Interest in unavailable colours: no stock reservation or payment."""
    user = identity(request)
    data = await payload(request)
    require_consent(data)
    color_id = number(data, "color", 1)
    subscribe = data.get("arrival") is True
    if subscribe and "web_guest" not in request and data.get("via_telegram") is True:
        # The bot delivers to the signed launch ID, even without a public handle.
        handle = user.get("username")
        contact = "@" + handle if isinstance(handle, str) and re.fullmatch(r"[a-zA-Z0-9_]{1,32}", handle) else "Telegram"
    else:
        contact = username_contact(data, request)
    if subscribe and "web_guest" in request and not request.get("email_matches",lambda _:False)(contact):
        raise web.HTTPForbidden(text="Подтвердите указанную почту для уведомления.")
    try:
        request_id = str(uuid.UUID(str(data.get("request_id"))))
    except (ValueError, TypeError):
        raise web.HTTPBadRequest(text="Откройте форму заново.")
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        color = db.execute("SELECT * FROM catalog_colors WHERE id=?", (color_id,)).fetchone()
        if not color:
            raise web.HTTPNotFound(text="Такого цвета нет в каталоге.")
        existing = db.execute(
            "SELECT id FROM shop_inquiries WHERE user_id=? AND request_id=?",
            (user["id"], request_id)).fetchone()
        if existing:
            return web.json_response({"id": existing["id"]})
        if color["stock"] > 0:
            raise web.HTTPConflict(text="Цвет появился в наличии — можно оформить заказ.")
        if subscribe:
            active=db.execute("""SELECT id FROM shop_inquiries WHERE user_id=? AND color_id=?
                AND deleted_at IS NULL AND arrival=0""",(user["id"],color_id)).fetchone()
            if active:
                return web.json_response({"id":active["id"]})
        count = db.execute(
            "SELECT COUNT(*) FROM shop_inquiries WHERE user_id=? "
            "AND created_at > datetime('now', '-1 day')", (user["id"],)
        ).fetchone()[0]
        if count >= 5:
            raise web.HTTPTooManyRequests(text="Слишком много запросов за день. Напишите менеджеру напрямую.")
        result = db.execute(
            "INSERT INTO shop_inquiries(user_id,color_id,contact,request_id,consent_version,arrival) VALUES(?,?,?,?,?,?)",
            (user["id"], color_id, contact.strip(), request_id, CONSENT_VERSION,0 if subscribe else None)
        )
    return web.json_response({"id": result.lastrowid}, status=201)


async def stock(request):
    """Commit only edited colours, with optimistic checks for the whole batch."""
    admin(request)
    data = await payload(request)
    # Retain single-row requests from earlier WebViews.
    batch = data.get("changes", [data])
    if not isinstance(batch, list) or not 1 <= len(batch) <= 128:
        raise web.HTTPBadRequest(text="Проверьте список цветов.")
    changes = {}
    for edit in batch:
        if not isinstance(edit, dict):
            raise web.HTTPBadRequest(text="Проверьте список цветов.")
        color_id = number(edit, "color", 1)
        if color_id in changes:
            raise web.HTTPBadRequest(text="Цвет повторяется в списке.")
        qty = number(edit, "stock", 0)
        previous = number(edit, "previous", 0)
        incoming = edit.get("incoming", False)
        before = edit.get("previous_incoming", False)
        if type(incoming) is not bool or type(before) is not bool:
            raise web.HTTPBadRequest(text="Неверный статус поставки.")
        changes[color_id] = (qty, int(incoming and qty == 0), color_id, previous, int(before))
    sweep_expired_orders()
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        for values in changes.values():
            result = db.execute(
                "UPDATE colors SET stock=?, incoming=? WHERE id=? AND stock=? AND incoming=? "
                "AND id IN (SELECT id FROM catalog_colors)", values)
            if result.rowcount != 1:
                raise web.HTTPConflict(text="Остаток или статус уже изменился. Изменения не сохранены.")
    return web.json_response({"ok": True})


async def manager_inquiries(request):
    admin(request)
    try:
        before = int(request.query.get("before", "0"))
        if before < 0 or before > 9223372036854775807:
            raise ValueError
    except ValueError:
        raise web.HTTPBadRequest(text="Некорректный номер запроса.")
    with closing(database.get_connection()) as db:
        rows = db.execute(
            "SELECT q.id,q.contact,q.created_at,q.notified,q.arrival,c.name AS color "
            "FROM shop_inquiries q JOIN catalog_colors c ON c.id=q.color_id "
            "WHERE q.deleted_at IS NULL AND (?=0 OR q.id<?) ORDER BY q.id DESC LIMIT 6", (before,before)).fetchall()
        count = db.execute(
            "SELECT COUNT(*) FROM shop_inquiries q JOIN catalog_colors c ON c.id=q.color_id "
            "WHERE q.deleted_at IS NULL").fetchone()[0]
    return web.json_response({"inquiries": [dict(row) for row in rows[:5]],
                              "count": count,
                              "next_before": rows[4]["id"] if len(rows)>5 else None})


async def delete_inquiry(request):
    """Hide the handled inquiry and erase its contact, retaining its dedupe key."""
    admin(request)
    with closing(database.get_connection()) as db, db:
        db.execute("PRAGMA secure_delete=ON")
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT * FROM shop_inquiries WHERE id=?", (request.match_info["id"],)).fetchone()
        if row:
            erase_inquiry_contact(db,row,int(time.time()),"manager_processed")
    return web.json_response({"ok": True})


async def cancel_test_orders(request):
    """Explicit admin action for the seven existing test orders, never a migration."""
    admin(request)
    data = await payload(request)
    if data.get("confirm") != "cancel-test-orders-1-7":
        raise web.HTTPBadRequest(text="Подтвердите отмену тестовых заказов №1–7.")
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute("SELECT * FROM live_orders WHERE id BETWEEN 1 AND 7 ORDER BY id").fetchall()
        if len(rows) != 7:
            raise web.HTTPConflict(text="Не найдены все семь тестовых заказов. Отмените их по отдельности.")
        if any((row["paid_at"] is not None or row["deferred_at"]) and not row["cancelled"] for row in rows):
            raise web.HTTPConflict(text="Есть оплаченный заказ. Проверьте возврат оплаты и отмените его отдельно.")
        sweep_count = 0
        for row in rows:
            if row["cancelled"]:
                continue
            yk.guard(db,row["id"])
            ozon_checkout.guard(db,row)
            cdek_shipping.guard(db,row)
            reservations.restore(db,row)
            db.execute("UPDATE shop_orders SET cancelled=1,cancel_reason='manager',cancelled_at=? WHERE id=?", (int(time.time()),row["id"]))
            db.execute("UPDATE promotion_uses SET released=1 WHERE order_id=?", (row["id"],))
            sweep_count += 1
    return web.json_response({"ok": True, "cancelled": sweep_count, "already_cancelled": 7-sweep_count})


def production_queue(db):
    """Paid work across all journal pages. Never send customer contacts or files."""
    rows = db.execute("""SELECT o.id,o.quantity,o.paid_at,o.deferred_at,o.pickup,o.details,
        COALESCE((SELECT stage FROM order_progress WHERE order_id=o.id
                  ORDER BY changed DESC,rowid DESC LIMIT 1),'paid') AS current_stage
        FROM live_orders o WHERE o.cancelled=0 AND o.completed_at IS NULL
        AND o.personal_erased_at IS NULL AND (o.paid_at IS NOT NULL OR o.deferred_at IS NOT NULL)
        ORDER BY coalesce(o.deferred_at,o.paid_at),o.id""")
    queue = []
    for row in rows:
        stage = row["current_stage"]
        if stage not in ("paid","production"):
            continue
        try:
            d = json.loads(row["details"])
        except (ValueError,TypeError):
            d = {}
        if not isinstance(d,dict):
            d = {}
        carrier = ("pickup" if row["pickup"] else
                   d.get("carrier","ozon") if d.get("oz_fee") else "cdek")
        queue.append(dict(id=row["id"],stage=stage,paid_at=row["paid_at"],deferred_at=row["deferred_at"],quantity=row["quantity"],
                          color=d.get("color") or "Цвет не указан",rpm=d.get("rpm") or 33,
                          durations=d.get("durations") if isinstance(d.get("durations"),list) else [],
                          rush=bool(d.get("rush",d.get("urgent"))),sleeve=bool(d.get("sleeve")),
                          label=bool(d.get("label")),carrier=carrier))
    # Stable within each priority, including payments in the same second.
    return sorted(queue,key=lambda item:(item["stage"]!="production",not item["rush"]))


async def manager_orders(request):
    """Private order journal, independent of Telegram notification delivery."""
    admin(request)
    try:
        before = int(request.query.get("before", "0"))
        if before < 0 or before > 9223372036854775807:
            raise ValueError
    except ValueError:
        raise web.HTTPBadRequest(text="Некорректный номер заказа.")
    sweep_expired_orders()
    with closing(database.get_connection()) as db:
        rows = db.execute(
            "SELECT id,completed_no,made,quantity,details,cancelled,paid_at,deferred_at,expires_at,indefinite,notified,created_at,cancel_reason,completed_at "
            "FROM live_orders WHERE (?=0 OR id<?) ORDER BY id DESC LIMIT 6",
            (before, before)).fetchall()
        stages = {r["id"]:profiles.stage(db,r) for r in rows}
        fiscal = {r["id"]:receipts.view(db,r["id"]) for r in rows}
        queue = production_queue(db) if not before else None
        print_queue = print_labels.queue(db,queue) if not before else None
        count = db.execute("SELECT COUNT(*) FROM live_orders").fetchone()[0]
        made=numbering.production_counts(db)
        fulfilled = db.execute("""SELECT count(*) FROM live_orders
            WHERE completed_no IS NOT NULL AND paid_at IS NOT NULL AND completed_at IS NOT NULL AND cancelled=0""").fetchone()[0]
        active = db.execute("SELECT COUNT(*) FROM live_orders WHERE cancelled=0 AND completed_at IS NULL").fetchone()[0]
        test_count = db.execute("SELECT COUNT(*) FROM live_orders WHERE id BETWEEN 1 AND 7").fetchone()[0]
        test_pending = db.execute("SELECT COUNT(*) FROM live_orders WHERE id BETWEEN 1 AND 7 AND cancelled=0").fetchone()[0]
    orders = []
    for row in rows[:5]:
        try:
            details = json.loads(row["details"])
            if not isinstance(details, dict):
                details = {}
        except (ValueError, TypeError):
            details = {}
        orders.append(dict(id=row["id"], made=bool(row["made"]), completed_no=row["completed_no"], indefinite=bool(row["indefinite"]), quantity=row["quantity"],reserved=details.get("reserved",True),expires_at=row["expires_at"],
                           color=details.get("color", "Цвет не указан"),
                           total=details.get("total"), created_at=row["created_at"],
                           cancelled=bool(row["cancelled"]), paid=bool(row["paid_at"]),
                           deferred=bool(row["deferred_at"] and not row["paid_at"]),receipt_note=(fiscal[row["id"]] or {}).get("note"),
                           stage=stages[row["id"]], notified=bool(row["notified"]), cancel_reason=row["cancel_reason"],
                           completed_at=row["completed_at"]))
    return web.json_response({"orders": orders, "made":made, "fulfilled":fulfilled, "production_queue":queue, "print_queue":print_queue, "count": count, "active": active,
                              "can_cancel_tests": test_count == 7 and test_pending > 0,
                              "next_before": orders[-1]["id"] if len(rows) > 5 else None})


async def withdraw(request):
    uid = identity(request)["id"]
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        expire_orders(db)
        row = db.execute("SELECT * FROM live_orders WHERE id=? AND user_id=?",
                         (request.match_info["id"],uid)).fetchone()
        if not row:
            raise web.HTTPNotFound(text="Заказ не найден.")
        if row["paid_at"] is not None or row["deferred_at"] or row["completed_at"] is not None:
            raise web.HTTPConflict(text="Для отмены принятого в работу заказа напиши в мастерскую.")
        if not row["cancelled"]:
            yk.guard(db,row["id"])
            reservations.close(db,row,"customer",int(time.time()))
    return web.json_response({"ok":True})


# Read-only print proof. ID zero never enters SQL, numbering, billing, stock or delivery.
PROOF_DIR = ROOT / "templates" / "print-test"


async def print_proof(request):
    admin(request)
    files = {key: {"name": key+".jpg", "size": (PROOF_DIR/(key+".jpg")).stat().st_size}
             for key in sorted(artwork.FIELDS)}
    return web.json_response(dict(id=0, proof=True, color="Чёрный", quantity=1, rpm=33,
                                  label=True, sleeve=True, files=files))


async def manager_order(request):
    admin(request)
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        expire_orders(db)
        row = db.execute("SELECT * FROM live_orders WHERE id=?", (request.match_info["id"],)).fetchone()
        if not row:
            raise web.HTTPNotFound(text="Заказ не найден.")
        cancelled = bool(row["cancelled"])
        if request.method == "POST" and not cancelled:
            if row["completed_at"] is not None:
                raise web.HTTPConflict(text="Выполненный заказ нельзя вернуть в складской резерв.")
            yk.guard(db,row["id"])
            ozon_checkout.guard(db,row)
            cdek_shipping.guard(db,row)
            reservations.restore(db,row)
            db.execute("UPDATE shop_orders SET cancelled=1,cancel_reason='manager',cancelled_at=? WHERE id=?", (int(time.time()),row["id"]))
            db.execute("UPDATE promotion_uses SET released=1 WHERE order_id=?", (row["id"],))
            cancelled = True
        inv=robopay.invoice(db,row["id"])
        details=json.loads(row["details"])
        billing=yk.details_for(db,row,details,inv)
        return web.json_response(dict(details, id=row["id"], cancelled=cancelled, **billing, cs=cdek_shipping.view(db,row["id"],True), oz=ozon_checkout.view(db,row["id"],True), parcel=cdek.parcel(db,row),
                                      boxes=cdek.boxes(row["quantity"]),
                                      made=bool(row["made"]),deferred=bool(row["deferred_at"] and not row["paid_at"]),fiscal=receipts.view(db,row["id"]),npd_enabled=npd_client.path().is_file(),
                                      stage=profiles.stage(db,row), pickup=bool(row["pickup"]), paid=bool(row["paid_at"]), paid_at=row["paid_at"],
                                      completed_no=row["completed_no"],indefinite=bool(row["indefinite"]), expires_at=row["expires_at"], cancel_reason=row["cancel_reason"],
                                      completed_at=row["completed_at"], personal_erased_at=row["personal_erased_at"],
                                      materials_erased_at=row["materials_erased_at"], privacy_hold=bool(row["privacy_hold"])))


async def set_made(request):
    """Private production note for work finished before dispatch or payment."""
    admin(request)
    flag=(await payload(request)).get("made")
    if type(flag) is not bool:
        raise web.HTTPBadRequest()
    with closing(database.get_connection()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        expire_orders(db)
        row=db.execute("SELECT * FROM live_orders WHERE id=?",(request.match_info["id"],)).fetchone()
        if (not row or row["cancelled"] or row["completed_at"] or row["personal_erased_at"]
                or profiles.stage(db,row) in ("ready","sent")):
            raise web.HTTPConflict(text="Обнови карточку заказа.")
        db.execute("UPDATE shop_orders SET made=? WHERE id=?",(int(flag),row["id"]))
    return web.json_response({"ok":True})


async def defer_payment(request):
    """Explicit owner action. No carrier call, invoice or revenue is created here."""
    admin(request)
    data = await payload(request)
    ref = int(request.match_info["id"])
    with closing(database.get_connection()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        expire_orders(db)
        row = db.execute("SELECT * FROM live_orders WHERE id=?", (ref,)).fetchone()
        if (not row or row["cancelled"] or row["pickup"] or row["paid_at"] or row["completed_at"]
                or row["personal_erased_at"] or -(1<<61)<row["user_id"]<=0):
            raise web.HTTPConflict(text="Нужна действующая неоплаченная заявка с доставкой.")
        details=json.loads(row["details"])
        fee=finance.delivery_fee(details)
        if not fee or data.get("total")!=details["total"] or not details.get("reserved",True):
            raise web.HTTPConflict(text="Проверь бронь, сумму заказа и выбранный тариф доставки.")
        if row["deferred_at"]:
            return web.json_response({"ok":True})
        yk.guard(db,ref)
        inv=robopay.invoice(db,ref)
        if inv and (inv["state"]!="open" or inv["deadline"]>time.time()):
            raise web.HTTPConflict(text="Дождись закрытия текущего счёта и проверь оплату в Робокассе.")
        if profiles.stage(db,row)!="waiting":
            raise web.HTTPConflict(text="Обнови статус заказа.")
        now=int(time.time())
        db.execute("UPDATE shop_orders SET deferred_at=?,indefinite=1,expires_at=NULL WHERE id=?",(now,ref))
        # Costs can change when a label is bought. Finance recognises income only on actual payment.
        db.execute("INSERT OR IGNORE INTO finance_orders(ref,shipping,freight) VALUES(?,?,?)",(ref,fee,fee))
        profiles.record(db,row,"production")
        if details.get("cdek_fee"):
            db.execute("INSERT OR IGNORE INTO shop_delivery(order_id,requested_at) VALUES(?,?)",(ref,now))
    return web.json_response({"ok":True})


def apply_payment(db,row,*,paid_at=None):
    if row["paid_at"] is None:
        details = json.loads(row["details"])
        if not details.get("reserved",True):
            reservations.take(db,details["items"])
        db.execute("UPDATE shop_orders SET paid_at=? WHERE id=?", (paid_at or int(time.time()), row["id"]))
        finance.snapshot(db,row["id"])
        shipping = finance.delivery_fee(details)
        if shipping and not row["deferred_at"]:
            db.execute("INSERT OR IGNORE INTO finance_orders(ref) VALUES(?)",(row["id"],))
            db.execute("UPDATE finance_orders SET shipping=?,freight=? WHERE ref=?",
                       (shipping,shipping,row["id"]))
        if not row["deferred_at"] and (row["pickup"] or details.get("oz_fee")):
            profiles.record(db,row,"paid")
    # Atomic with payment confirmation: retries must not enqueue duplicate requests.
    if json.loads(row["details"]).get("oz_fee"):
        return
    if not row["pickup"] and row["completed_at"] is None and row["personal_erased_at"] is None and (row["user_id"]>0 or row["user_id"]<=-(1<<61)):
        db.execute("INSERT OR IGNORE INTO shop_delivery(order_id,requested_at) VALUES(?,?)",
                   (row["id"], int(time.time())))


async def mark_paid(request):
    admin(request)
    data = await payload(request) if isinstance(request,web.Request) and request.get("body_size") else {}
    method = data.get("method","manual")
    if method not in ("manual","sber"):
        raise web.HTTPBadRequest(text="Неизвестный способ оплаты.")
    via_sber = method == "sber"
    attached = data.get("bank_check")
    if "bank_check" in data and (not via_sber or not isinstance(attached,dict)):
        raise web.HTTPBadRequest(text="Проверь способ оплаты и чек.")
    if via_sber and data.get("issue_receipt") is not False:
        raise web.HTTPConflict(text="Для перевода на Сбер выпуск чека в «Круге» отключён.")
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        expire_orders(db)
        row = db.execute("SELECT * FROM live_orders WHERE id=?", (request.match_info["id"],)).fetchone()
        if not row:
            raise web.HTTPNotFound(text="Заказ не найден.")
        if row["cancelled"]:
            # Commit expiry before rejecting, so released stock is not rolled back.
            db.commit()
            raise web.HTTPConflict(text="Заказ уже отменён. Оформите новый заказ перед оплатой.")
        inv=robopay.invoice(db,row["id"])
        yk.guard(db,row["id"],include_paid=True)
        if inv and inv["state"]=="review":
            raise web.HTTPConflict(text="Сначала сверьте поступление в Робокассе.")
        if row["paid_at"] is None:
            if row["personal_erased_at"] or row["completed_at"] or (inv and inv["state"]=="paid"):
                raise web.HTTPConflict(text="Заказ закрыт. Обнови карточку.")
            total = json.loads(row["details"]).get("total")
            if via_sber or (npd_client.path().is_file() and total):
                if not total or data.get("total") != total:
                    raise web.HTTPConflict(text="Обнови заказ и проверь сумму оплаты.")
                if not via_sber and data.get("issue_receipt") is not True:
                    raise web.HTTPConflict(text="Обнови заказ и подтверди сумму для чека.")
                if inv and inv["state"]=="open" and data.get("invoice") != inv["id"]:
                    raise web.HTTPConflict(text="У заказа есть счёт. Сначала проверь оплату в Робокассе.")
            elif data.get("issue_receipt"):
                raise web.HTTPConflict(text="Настройки чеков изменились. Обнови карточку.")
        elif via_sber:
            previous = receipts.view(db,row["id"])
            if not previous or not previous.get("sber"):
                raise web.HTTPConflict(text="Заказ уже оплачен другим способом. Проверь чек.")
        apply_payment(db,row)
        receipts.enqueue(db,row,"manual",sber=via_sber)
        if attached is not None:
            job=db.execute("SELECT * FROM fiscal_receipts WHERE ref=?",(row["id"],)).fetchone()
            if not job or not job["sber"] or not receipts.eligible(db,job):
                raise web.HTTPConflict(text="Заказ или оплата изменились. Обнови карточку.")
            # One transaction for the payment and its delivery job, including on retry.
            if row["paid_at"] is None:
                receipts.check_bank_link(db,job,attached,queue=True)
            elif not job["receipt"] or receipts.url(job["receipt"])!=attached.get("link"):
                raise web.HTTPConflict(text="Заказ уже оплачен. Проверь чек в карточке.")
    return web.json_response({"ok": True})


async def hide_order(request):
    admin(request)
    data = await payload(request)
    ref = request.match_info["id"]
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM live_orders WHERE id=?", (ref,)).fetchone()
        if not row:
            raise web.HTTPNotFound(text="Заказ уже удалён.")
        if (row["privacy_hold"] or data.get("number") != row["display_no"]
                or type(data.get("restock")) is not bool or data.get("stage") != profiles.stage(db,row)):
            raise web.HTTPConflict(text="Проверьте статус заказа и наличие спора.")
        ozon_checkout.guard(db,row)
        cdek_shipping.guard(db,row)
        yk.guard(db,row["id"])
        db.execute("INSERT INTO hidden_orders VALUES(?,?)",(ref,int(time.time())))
        if not row["cancelled"] and data["restock"]:
            reservations.restore(db,row)
        if not row["paid_at"]:
            db.execute("UPDATE promotion_uses SET released=1 WHERE order_id=?",(ref,))
        if not row["completed_at"] and not row["cancelled"]:
            db.execute("UPDATE shop_orders SET cancelled=1,cancel_reason='hidden',cancelled_at=? WHERE id=?",
                       (int(time.time()),ref))
    return web.json_response({"ok": True})


def reviewed(db, uid):
    return db.execute("""SELECT 1 FROM reviews r JOIN shop_orders o ON o.id=r.order_id
        WHERE o.user_id IN (?,?) AND o.id>? AND r.submitted IS NOT NULL LIMIT 1""",
        (uid,account_links.shared(db,uid),numbering.offset(db))).fetchone() is not None


async def complete_order(request):
    admin(request)
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT * FROM live_orders WHERE id=?", (request.match_info["id"],)).fetchone()
        if not row:
            raise web.HTTPNotFound()
        if row["cancelled"] or row["paid_at"] is None:
            raise web.HTTPConflict(text="Выполненным можно отметить только оплаченный и неотменённый заказ.")
        if row["completed_at"] is None:
            shipment=cdek_shipping.record(db,row["id"])
            if shipment and (profiles.stage(db,row)!="sent" or shipment["status"]!="DELIVERED"):
                raise web.HTTPConflict(text="Дождитесь вручения и обновите статус СДЭК.")
            if json.loads(row["details"]).get("oz_fee"):
                shipment=ozon_checkout.record(db,row["id"])
                if not shipment or not shipment["order_number"] or any(p["status"]!="delivered" for p in json.loads(shipment["packages"])):
                    raise web.HTTPConflict(text="Дождитесь получения всех отправлений и обновите статус доставки.")
            if (row["user_id"] > 0 or row["user_id"] <= -(1<<61)) and not reviewed(db,row["user_id"]):
                db.execute("INSERT OR IGNORE INTO reviews(order_id,state) VALUES(?,'invited')", (row["id"],))
            db.execute("UPDATE shop_orders SET completed_at=? WHERE id=?", (int(time.time()),row["id"]))
        numbering.assign_completed(db)
        serial=db.execute("SELECT completed_no FROM live_orders WHERE id=?",(row["id"],)).fetchone()[0]
    return web.json_response({"ok":True,"completed_no":serial})


DELIVERY_CONSENT = "2026-12-12-delivery"
DELIVERY_FIELDS = {"name": 150, "phone": 32, "city": 100, "pickup": 250}


def erase_delivery(db, row, now, reason):
    db.execute("DELETE FROM cdek_shipments WHERE ref=?", (row["id"],))
    db.execute("""UPDATE shop_orders SET details=json_remove(details,'$.cdek_point')
                  WHERE id=? AND json_valid(details) AND details LIKE '%"cdek_point"%'""",(row["id"],))
    if db.execute("DELETE FROM oz_shipping WHERE ref=?",(row["id"],)).rowcount:
        privacy_event(db,now,"order",row["id"],row["user_id"],"delivery_contact",reason)
    d = db.execute("SELECT fields FROM shop_delivery WHERE order_id=?", (row["id"],)).fetchone()
    if d:
        db.execute("DELETE FROM shop_delivery WHERE order_id=?", (row["id"],))
        if d["fields"] is not None:
            privacy_event(db,now,"order",row["id"],row["user_id"],"delivery_contact",reason)


def delivery_state(d):
    if not d:
        return {"requested": False, "fields": None}
    return {"requested": True, "fields": json.loads(d["fields"]) if d["fields"] else None,
            "sent": d["request_sent"] == d["request_rev"], "submitted_at": d["submitted_at"]}


async def postal_quote(request):
    """Manager estimate only, no recipient details or shipment registration."""
    admin(request)
    data = await payload(request)
    origin, destination = data.get("origin"), data.get("destination")
    if not all(isinstance(s, str) and re.fullmatch(r"[1-9][0-9]{5}", s)
               for s in (origin, destination)):
        raise web.HTTPBadRequest(text="Проверьте оба шестизначных индекса.")
    dimensions = [data.get(k) for k in ("length", "width", "height")]
    weight = data.get("weight")
    if (type(weight) is not int or not 1 <= weight <= 20000 or
            any(type(n) is not int or not 1 <= n <= 300 for n in dimensions) or sum(dimensions)>300):
        raise web.HTTPBadRequest(text="Укажите вес до 20 кг и целые размеры с суммой до 300 см.")
    length, width, height = dimensions
    # Postal tariff density is 200 kg/m³. Round up to integer grams.
    volume = (length * width * height + 4) // 5
    chargeable = max(weight, volume)
    if chargeable > 20000:
        raise web.HTTPBadRequest(text="Объёмный вес превышает 20 кг. Проверьте габариты.")
    limit_requests(identity(request)["id"], "postal-quote", 15)
    try:
        url = ("https://tariff.pochta.ru/v2/calculate/tariff/delivery?json&object=4030"
               f"&from={origin}&to={destination}&weight={chargeable}")
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.get(url, allow_redirects=False) as response:
                if response.status == 400:
                    raise web.HTTPBadRequest(text="Почта не рассчитала маршрут. Проверьте индексы отделений.")
                if response.status != 200:
                    raise ValueError()
                result = await response.json(content_type=None)
        if (not isinstance(result,dict) or result.get("errors") or result.get("id") != 4030 or
                result.get("from") != int(origin) or result.get("to") != int(destination) or
                result.get("weight") != chargeable or type(result.get("paynds")) is not int or
                result["paynds"] <= 0):
            raise ValueError()
        delivery = result.get("delivery") or {}
        days = [delivery.get("min"), delivery.get("max")] if isinstance(delivery,dict) else []
        if not days or not all(type(n) is int for n in days) or not 0 <= days[0] <= days[1]:
            days = None
        return web.json_response(dict(kopecks=result["paynds"], days=days, volume=volume, weight=chargeable))
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        raise web.HTTPBadGateway(text="Нет ответа от Почты России.")


async def manager_delivery(request):
    admin(request)
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM live_orders WHERE id=?", (request.match_info["id"],)).fetchone()
        if not row:
            raise web.HTTPNotFound()
        d = db.execute("SELECT * FROM shop_delivery WHERE order_id=?", (row["id"],)).fetchone()
        if row["cancelled"] or row["personal_erased_at"] is not None:
            return web.json_response({"requested": False, "fields": None})
        if request.method == "POST":
            if json.loads(row["details"]).get("oz_fee") or row["pickup"] or not (row["paid_at"] or row["deferred_at"]) or row["completed_at"] or -(1<<61)<row["user_id"]<=0:
                raise web.HTTPConflict(text="Доставку можно запросить только для оплаченного активного заказа.")
            if not d:
                db.execute("INSERT INTO shop_delivery(order_id,requested_at) VALUES(?,?)",
                           (row["id"],int(time.time())))
            elif not d["fields"]:
                db.execute("UPDATE shop_delivery SET requested_at=?,request_rev=request_rev+1,request_attempt=0 WHERE order_id=?",
                           (int(time.time()),row["id"]))
            d = db.execute("SELECT * FROM shop_delivery WHERE order_id=?", (row["id"],)).fetchone()
        return web.json_response(delivery_state(d))


async def customer_delivery(request):
    user = identity(request)
    data = await payload(request) if request.method == "POST" else None
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM live_orders WHERE id=? AND user_id=?",
                         (request.match_info["id"],user["id"])).fetchone()
        if not row or row["cancelled"] or row["personal_erased_at"] is not None:
            raise web.HTTPNotFound(text="Форма доставки недоступна.")
        d = db.execute("SELECT * FROM shop_delivery WHERE order_id=?", (row["id"],)).fetchone()
        if not d or row["pickup"] or not (row["paid_at"] or row["deferred_at"]):
            raise web.HTTPNotFound(text="Менеджер ещё не запросил данные доставки.")
        locked=bool(cdek_shipping.record(db,row["id"])) or profiles.stage(db,row)=="sent"
        if request.method == "POST":
            if locked:
                raise web.HTTPConflict(text="Данные переданы в СДЭК. Изменить их уже нельзя.")
            if row["completed_at"]:
                raise web.HTTPConflict(text="Заказ уже выполнен. Обратитесь к менеджеру.")
            if data.get("consent_version") != DELIVERY_CONSENT:
                raise web.HTTPBadRequest(text="Подтвердите согласие на обработку данных доставки.")
            fields = {}
            for key, maximum in DELIVERY_FIELDS.items():
                value = data.get(key)
                if not isinstance(value,str) or not 1 <= len(value.strip()) <= maximum or any(ord(c)<32 for c in value):
                    raise web.HTTPBadRequest(text="Проверьте все поля доставки.")
                fields[key] = value.strip()
            if not re.fullmatch(r"[+0-9 ()-]+",fields["phone"]) or not 10 <= len(re.sub(r"\D","",fields["phone"])) <= 15:
                raise web.HTTPBadRequest(text="Проверьте номер телефона.")
            detail=json.loads(row["details"])
            prepaid=bool(detail.get("cdek_fee"))
            if prepaid and (not data.get("pvz") or data["pvz"]!=detail["cdek_point"]["code"]):
                raise web.HTTPConflict(text="Доставка оплачена до выбранного при заказе пункта.")
            if data.get("pvz"):
                point=cdek_shipping.check_point(data["pvz"],cdek_shipping.packs(db,row),prepaid=prepaid)
                fields.update(city=point["city"],pickup=point["address"],pvz=point["code"])
                if not prepaid:
                    cdek_shipping.accept(data,fields,row)
                previous=json.loads(d["fields"] or "{}")
                if not fields.get("fee") and previous.get("fee") and previous.get("pvz")==fields["pvz"]:
                    fields["fee"]=previous["fee"]
            encoded = json.dumps(fields,ensure_ascii=False)
            if encoded != d["fields"]:
                db.execute("UPDATE shop_delivery SET fields=?,consent_version=?,submitted_at=?,revision=revision+1,notice_attempt=0 WHERE order_id=?",
                           (encoded,DELIVERY_CONSENT,int(time.time()),row["id"]))
            d = db.execute("SELECT * FROM shop_delivery WHERE order_id=?", (row["id"],)).fetchone()
        return web.json_response(dict(delivery_state(d),deferred=bool(row["deferred_at"] and not row["paid_at"]),prepaid=json.loads(row["details"]).get("cdek_fee"),preferred=json.loads(row["details"]).get("cdek_point"),parcel=cdek.parcel(db,row),rates=cdek.rates_ready(),readonly=locked or bool(row["completed_at"]),id=row["id"],manager_url=manager_telegram_url()))


async def order_privacy(request):
    admin(request)
    data=await payload(request)
    with closing(database.get_connection()) as db, db:
        db.execute("PRAGMA secure_delete=ON")
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT * FROM live_orders WHERE id=?", (request.match_info["id"],)).fetchone()
        if not row:
            raise web.HTTPNotFound()
        if data.get("action") in ("hold","unhold"):
            db.execute("UPDATE shop_orders SET privacy_hold=? WHERE id=?", (int(data["action"]=="hold"),row["id"]))
        elif data.get("action")=="erase" and data.get("confirm")=="no_remaining_legal_basis":
            if row["privacy_hold"] or not (row["cancelled"] or row["completed_at"] is not None):
                raise web.HTTPConflict(text="Сначала завершите заказ или урегулируйте спор и снимите удержание.")
            erase_order_personal(db,row,int(time.time()),"manager_confirmed_no_legal_basis")
        else:
            raise web.HTTPBadRequest(text="Некорректное действие.")
    return web.json_response({"ok":True})


async def privacy_journal(request):
    admin(request)
    with closing(database.get_connection()) as db:
        rows=db.execute("SELECT * FROM privacy_events ORDER BY id DESC").fetchall()
    return web.json_response({"system":"KROOG SQLite","events":[dict(row) for row in rows]},
                             headers={"Content-Disposition":"attachment; filename=kroog-privacy-journal.json"})


async def download_artwork(request):
    admin(request)
    return await serve_order_file(request, int(request.match_info["id"]), request.match_info["field"])


async def serve_order_file(request, order_id, field):
    if order_id == 0:
        if field not in artwork.FIELDS:
            raise web.HTTPNotFound()
        return web.FileResponse(PROOF_DIR / (field+".jpg"), headers={
            "Content-Disposition": 'attachment; filename="'+field+'.jpg"',
            "Cache-Control": "private, no-store",
        })
    with closing(database.get_connection()) as db:
        row = db.execute("SELECT details,display_no FROM live_orders WHERE id=?", (order_id,)).fetchone()
    if not row:
        raise web.HTTPNotFound(text="Заказ не найден.")
    details = json.loads(row["details"])
    if field in ("audio_a", "audio_b"):
        return await artwork.side_archive(request, order_id, details.get("files", {}), field[-1], numbering.code(order_id))
    path, original = artwork.stored_file(order_id, details.get("files", {}), field)
    return web.FileResponse(path, headers={
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote(original),
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    })


async def notify_once(bot):
    """Try each pending notification independently; never mark failed sends as sent."""
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
    with closing(database.get_connection()) as db:
        orders = db.execute(
            "SELECT id,display_no,details,expires_at,indefinite,quantity FROM live_orders "
            "WHERE notified=0 AND cancelled=0 ORDER BY id LIMIT 50").fetchall()
    for order in orders:
        ref = order["id"]
        number = numbering.code(ref)
        try:
            o = json.loads(order["details"])
            options = ", ".join(title for k,title in (
                ("sleeve","конверт с дизайном заказчика"),
                ("label","яблоко с дизайном заказчика"),
                ("rush","вне очереди")) if o.get(k)) or "без доплат"
            message = (f"Заявка {number}\n{o.get('color', 'Цвет не указан')} · всего {order['quantity']} шт.\n{options}\n"
                       f"Итого {o.get('total', '—')} ₽")
            if o.get("carrier")=="pickup":
                preference={"cash":"наличными","online":"онлайн по ссылке"}.get(o.get("pickup_payment"))
                message += "\nСамовывоз"+(" · "+preference if preference else "")
            if o.get("oz_fee"):
                message += f"\nВключена доставка {'Почтой России' if o.get('carrier')=='postal' else 'Ozon'} · {o['oz_fee']/100:.2f} ₽"
            if o.get("cdek_fee"):
                message += f"\nВключена доставка СДЭК · {o['cdek_fee']/100:.2f} ₽"
            if not o.get("reserved",True):
                message += "\nБез резерва · списание при подтверждении оплаты"
            elif order["indefinite"]:
                message += "\nБессрочная бронь"
            elif order["expires_at"]:
                from zoneinfo import ZoneInfo
                message += datetime.fromtimestamp(order["expires_at"],ZoneInfo("Europe/Moscow")).strftime("\nРезерв до %d.%m %H:%M МСК")
            if o.get("sleeve") or o.get("label"):
                message += f"\nФайлов прикреплено: {len(o.get('files') or {})}"
            if o.get("promo_applied"):
                message += f"\nПромокод: {o.get('promo_code', '')} ({o.get('promo_percent', '')}%)"
            message += f"\nСкорость: {o.get('rpm', 33)} RPM"
            from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
            parts = urlsplit(config.MINIAPP_URL)
            query = dict(parse_qsl(parts.query, keep_blank_values=True))
            query["order"] = str(ref)
            link = WebAppInfo(url=urlunsplit(parts._replace(query=urlencode(query))))
            try:
                await bot.send_message(config.ADMIN_ID, message, parse_mode=None,
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Открыть заказ",web_app=link)]]))
            except TelegramBadRequest:
                # Invalid WebApp button must not prevent delivery of the order itself.
                await bot.send_message(config.ADMIN_ID,
                    message + "\nКарточка: приложение → Склад → Заказы.", parse_mode=None)
            with closing(database.get_connection()) as db, db:
                db.execute("UPDATE shop_orders SET notified=1 WHERE id=?", (ref,))
        except Exception as exc:
            # Do not expose order contents or Telegram API payloads in logs.
            logging.warning("Manager notification %s pending (%s)", ref, type(exc).__name__)
    # Retry delivery messages independently. Never include recipient details in Telegram.
    now = int(time.time())
    with closing(database.get_connection()) as db:
        deliveries = db.execute("SELECT o.display_no,o.paid_at,o.deferred_at,d.requested_at,d.order_id,d.request_rev,d.revision,d.fields,o.user_id,o.details,d.request_sent,d.notice_sent,d.request_attempt,d.notice_attempt "
                                "FROM shop_delivery d JOIN live_orders o ON o.id=d.order_id "
                                "WHERE o.cancelled=0 AND o.completed_at IS NULL AND o.personal_erased_at IS NULL AND "
                                "((d.fields IS NULL AND d.request_sent<d.request_rev AND d.request_attempt<=?) OR "
                                "(d.fields IS NOT NULL AND d.notice_sent<d.revision AND d.notice_attempt<=?)) LIMIT 20",
                                (now-300,now-300)).fetchall()
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
    for d in deliveries:
        ref=d["order_id"]
        number=numbering.code(ref)
        customer=d["fields"] is None
        col="request" if customer else "notice"
        rev=d["request_rev"] if customer else d["revision"]
        try:
            with closing(database.get_connection()) as db, db:
                if not db.execute(f"UPDATE shop_delivery SET {col}_attempt=? WHERE order_id=? AND requested_at=?",
                                  (now,ref,d["requested_at"])).rowcount:
                    continue
            parts=urlsplit(config.MINIAPP_URL)
            query=dict(parse_qsl(parts.query,keep_blank_values=True))
            query.pop("order",None)
            query.pop("delivery",None)
            query["delivery" if customer else "order"]=str(ref)
            link=WebAppInfo(url=urlunsplit(parts._replace(query=urlencode(query))))
            title="Заполнить данные доставки" if customer else "Открыть заказ"
            message=(f"Оплата заказа {number} подтверждена! Заполните данные для будущей доставки СДЭК в приложении."
                     if customer else f"Клиент заполнил или обновил данные доставки для заказа {number}.")
            deferred=bool(d["deferred_at"] and not d["paid_at"])
            if customer and deferred:
                message=f"Заказ {number} принят в работу с отсрочкой оплаты. Заполните данные доставки СДЭК в приложении. При получении платить не нужно."
            if customer and d["user_id"]<0:
                await asyncio.to_thread(verification.mail_message,json.loads(d["details"])["contact"],
                    f"Круг · Доставка заказа {number}",
                    (f"Заказ {number} принят с отсрочкой оплаты. " if deferred else f"Заказ {number} оплачен. ")+
                    "Откройте https://kroogvinyl.ru/?profile=orders и войдите по этой почте. "
                    "В профиле нажмите «Указать доставку» и заполните данные получателя. " +
                    ("При получении платить не нужно." if deferred else "Доставка СДЭК оплачена." if json.loads(d["details"]).get("cdek_fee")
                     else "Доставка оплачивается при получении."))
            else:
                await bot.send_message(d["user_id"] if customer else config.ADMIN_ID,message,parse_mode=None,
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=title,web_app=link)]]))
            with closing(database.get_connection()) as db, db:
                db.execute(f"UPDATE shop_delivery SET {col}_sent=MAX({col}_sent,?) WHERE order_id=?", (rev,ref))
        except Exception as exc:
            logging.warning("Delivery notification %s pending (%s)",ref,type(exc).__name__)
    with closing(database.get_connection()) as db:
        requests = db.execute(
            "SELECT q.id, q.user_id, q.contact, c.name, c.incoming FROM shop_inquiries q "
            "JOIN catalog_colors c ON c.id=q.color_id "
            "WHERE q.notified=0 AND q.deleted_at IS NULL ORDER BY q.id LIMIT 20").fetchall()
    for inquiry_row in requests:
        try:
            await bot.send_message(
                config.ADMIN_ID,
                f"Запрос цвета №{inquiry_row['id']}\n"
                f"Цвет: {inquiry_row['name']} ({'в пути' if inquiry_row['incoming'] else 'под заказ'})\n"
                "Карточка: приложение → Склад → Запросы цветов.", parse_mode=None)
            with closing(database.get_connection()) as db, db:
                db.execute("UPDATE shop_inquiries SET notified=1 WHERE id=?", (inquiry_row["id"],))
        except Exception as exc:
            logging.warning("Colour inquiry %s pending (%s)", inquiry_row["id"], type(exc).__name__)


async def my_profile(request):
    user = identity(request)
    before = request.query.get("before","9223372036854775807")
    if not re.fullmatch("[0-9]{1,19}",before) or int(before)>9223372036854775807:
        raise web.HTTPBadRequest()
    data = await payload(request) if request.method=="POST" else None
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        expire_orders(db)
        if data is not None:
            if set(data) != {"updates"}:
                raise web.HTTPBadRequest(text="Доступно только изменение уведомлений.")
            profiles.save(db,user["id"],data)
        promo_recipients.remember_launch(db,request,user)
        page=profiles.read(db,user,int(before))
        already_reviewed=reviewed(db,user["id"])
        for o in page["orders"]:
            if o.get("review")=="invited" and already_reviewed:
                o["review"]=None
            if o.get("review")=="published":
                reply=db.execute("SELECT body,created FROM review_replies WHERE order_id=?",(o["id"],)).fetchone()
                if reply:
                    o["reply"]=dict(reply)
            # The other channel can display the order, never its private billing or address forms.
            if o["external"]:
                continue
            fiscal=receipts.view(db,o["id"])
            if fiscal and fiscal["link"] and not o["cancelled_at"]:
                o["receipt_url"]=fiscal["link"]
            if o.get("oz_fee"):
                o["oz"]=ozon_checkout.view(db,o["id"])
            cs=cdek_shipping.view(db,o["id"])
            if cs:
                o["cs"]=cs
            if not cs and o["stage"]!="sent" and (o["paid_at"] or o["deferred"]) and not (o["pickup"] or o["completed_at"] or o["cancelled_at"]):
                delivery=db.execute("SELECT fields IS NOT NULL FROM shop_delivery WHERE order_id=?",(o["id"],)).fetchone()
                if delivery:
                    o["delivery_form"]="edit" if delivery[0] else "new"
            yinv=yk.invoice(db,o["id"])
            url=yk.link(yinv) if yinv else robopay.link(robopay.invoice(db,o["id"]))
            if yinv and not o["paid_at"]:
                o["payment_pending"]=True
            if url and not o["paid_at"] and not o["cancelled_at"]:
                o["payment_url"]=url
        return web.json_response(page)


async def advance_order(request):
    admin(request)
    target = (await payload(request)).get("stage")
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM live_orders WHERE id=?", (request.match_info["id"],)).fetchone()
        if not row or not (row["paid_at"] or row["deferred_at"]) or row["completed_at"] or row["cancelled"] or (-(1 << 61) < row["user_id"] <= 0):
            raise web.HTTPConflict(text="Требуется активный оплаченный заказ.")
        shipment=cdek_shipping.record(db,row["id"])
        if target=="sent" and row["deferred_at"] and json.loads(row["details"]).get("cdek_fee") and not shipment:
            raise web.HTTPConflict(text="Сначала создай накладную СДЭК.")
        if target=="sent" and shipment and not shipment["track"]:
            raise web.HTTPConflict(text="Дождитесь трек-номера СДЭК.")
        if target=="sent" and json.loads(row["details"]).get("oz_fee"):
            shipment=ozon_checkout.record(db,row["id"])
            if not shipment or not shipment["order_number"] or any(
                p["status"] not in ("ready_for_shipping","in_container","acceptance_in_progress","on_way","in_delivery_point","in_courier_service","delivered")
                for p in json.loads(shipment["packages"])):
                raise web.HTTPConflict(text="Подтвердите сборку и обновите статус доставки.")
        current = profiles.stage(db,row)
        transitions = {"paid":"production","production":"ready" if row["pickup"] else "sent"}
        if target != transitions.get(current,"") or target not in profiles.STAGES:
            raise web.HTTPConflict(text="Обновите карточку заказа.")
        profiles.record(db,row,target)
    return web.json_response({"ok":True})


async def set_pickup(request):
    admin(request)
    pickup = (await payload(request)).get("pickup")
    if type(pickup) is not bool:
        raise web.HTTPBadRequest()
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM live_orders WHERE id=?", (request.match_info["id"],)).fetchone()
        if not row or row["cancelled"] or row["completed_at"] or row["personal_erased_at"]:
            raise web.HTTPConflict(text="Заказ закрыт.")
        details=json.loads(row["details"])
        if finance.delivery_fee(details) or details.get("carrier")=="pickup":
            raise web.HTTPConflict(text="Для изменения способа получения пересоздайте заказ с новым расчётом.")
        if bool(row["pickup"]) != pickup:
            yk.guard(db,row["id"])
            cdek_shipping.guard(db,row)
            if profiles.stage(db,row) in ("sent","ready"):
                raise web.HTTPConflict(text="Способ получения уже зафиксирован.")
            if pickup:
                erase_delivery(db, row, int(time.time()), "pickup")
            elif row["paid_at"]:
                db.execute("INSERT INTO shop_delivery(order_id,requested_at) VALUES(?,?)",
                           (row["id"], int(time.time())))
            db.execute("UPDATE shop_orders SET pickup=? WHERE id=?", (pickup, row["id"]))
    return web.json_response({"ok": True})


def review_images(images):
    import base64
    import io
    from PIL import Image, ImageOps
    if not isinstance(images, list) or len(images) > 3:
        raise web.HTTPBadRequest(text="Прикрепите до трёх фотографий.")
    result = []
    for encoded in images:
        try:
            if not isinstance(encoded, str) or len(encoded) > 2800000:
                raise ValueError()
            with Image.open(io.BytesIO(base64.b64decode(encoded, validate=True)), formats=["JPEG"]) as photo:
                if max(photo.size) > 1920:
                    raise ValueError()
                clean = ImageOps.exif_transpose(photo).convert("RGB")
                output = io.BytesIO()
                clean.save(output, "JPEG", quality=88)
                result.append(output.getvalue())
        except (OSError, ValueError, Image.DecompressionBombError):
            raise web.HTTPBadRequest(text="Не удалось обработать фото. Попробуйте другой снимок.")
    return result


def review_order(db, request):
    uid = identity(request)["id"]
    row = db.execute("""SELECT o.id, o.created_at, r.state FROM live_orders o
        JOIN reviews r ON r.order_id=o.id WHERE o.id=? AND o.user_id IN (?,?)
        AND o.completed_at IS NOT NULL AND o.cancelled=0 AND o.personal_erased_at IS NULL""",
        (request.match_info["id"],uid,account_links.shared(db,uid))).fetchone()
    if row and row["state"]=="invited" and reviewed(db,uid):
        raise web.HTTPConflict(text="Вы уже оставили отзыв.")
    if not row:
        raise web.HTTPNotFound(text="Отзыв доступен автору выполненного заказа.")
    return row


async def review_upload(request):
    return await review_media.upload(request, review_order)


async def review_form(request):
    with closing(database.get_connection()) as db:
        row = review_order(db, request)
        user = identity(request)
        saved = db.execute("SELECT name FROM customer_profiles WHERE user_id=?", (user["id"],)).fetchone()
        fallback = user.get("first_name","")[:60] if user["id"]>0 else ""
        row = dict(row, default_name=saved[0] if saved and saved[0] else fallback)
    if request.method == "GET" or row["state"] != "invited":
        return web.json_response(dict(row))
    data = await payload(request)
    name, body, rating = data.get("name"), data.get("body"), data.get("rating")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60 or not isinstance(body, str) or not 1 <= len(body.strip()) <= REVIEW_BODY_LIMIT:
        raise web.HTTPBadRequest(text=f"Укажите имя и напишите отзыв до {REVIEW_BODY_LIMIT} символов.")
    if type(rating) is not int or rating not in range(1, 6) or data.get("publish") is not True:
        raise web.HTTPBadRequest(text="Выберите оценку и подтвердите согласие на публикацию.")
    media = review_media.keys(data.get("media", []))
    if media and data.get("photos"):
        raise web.HTTPBadRequest()
    photos = await asyncio.to_thread(review_images, data.get("photos", []))
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = review_order(db, request)
        if row["state"] == "invited":
            db.execute("""UPDATE reviews SET name=?,body=?,rating=?,submitted=?,state='pending',
                sent=0,attempt=0 WHERE order_id=?""", (name.strip(), body.strip(), rating, int(time.time()), row["id"]))
            db.execute("""DELETE FROM reviews WHERE state='invited' AND order_id IN
                (SELECT id FROM live_orders WHERE user_id IN (?,?))""",
                       (user["id"], account_links.shared(db,user["id"])))
            review_media.attach(db, row["id"], media)
            db.executemany("INSERT INTO review_photos(order_id,image) VALUES(?,?)",
                           [(row["id"], photo) for photo in photos])
        response = dict(review_order(db, request))
    review_media.discard(row["id"])
    return web.json_response(response)


async def review_list(request):
    pending = request.query.get("pending") == "1"
    if pending:
        admin(request)
    manager = isinstance(request,web.Request) and is_manager(request)
    state = "pending" if pending else "published"
    focus = request.query.get("focus") if pending else None
    before = request.query.get("before", "9223372036854775807")
    if not re.fullmatch("[0-9]{1,19}", before):
        raise web.HTTPBadRequest()
    with closing(database.get_connection()) as db:
        rows = db.execute("""SELECT r.order_id,r.name,r.body,r.rating,r.submitted,o.completed_no FROM reviews r
            JOIN live_orders o ON r.order_id=o.id WHERE r.state=? AND r.order_id<? AND (? IS NULL OR r.order_id=?)
            ORDER BY order_id DESC LIMIT 20""", (state, before, focus, focus)).fetchall()
        items = []
        for row in rows:
            media = [dict(x) for x in db.execute("SELECT id,kind FROM review_photos WHERE order_id=? ORDER BY id",
                                                  (row["order_id"],))]
            reply = db.execute("SELECT body,created,updated,revision FROM review_replies WHERE order_id=?",
                               (row["order_id"],)).fetchone()
            item = dict(row, photos=[x["id"] for x in media if x["kind"]=="photo"], media=media,
                        reply=dict(reply) if reply else None, number=row["completed_no"] or numbering.code(row["order_id"]))
            item.pop("completed_no")
            if manager:
                item["manager_ref"]=row["order_id"]
            if not pending:
                item.pop("order_id")
            items.append(item)
    return web.json_response({"items": items, "next": rows[-1]["order_id"] if len(rows)==20 else None})


async def review_photo(request):
    # A native video player cannot supply Telegram headers. The public route
    # only serves approved material, including for Range/HEAD requests.
    public = request.path.startswith("/review-media/")
    with closing(database.get_connection()) as db:
        row = db.execute("""SELECT image,filename,kind,state FROM review_photos JOIN reviews USING(order_id)
            WHERE order_id IN (SELECT id FROM live_orders) AND id=?""", (request.match_info["id"],)).fetchone()
    if not row or (row["state"]!="published" and
                   (public or row["state"]!="pending" or not is_manager(request))):
        raise web.HTTPNotFound()
    headers = {"Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff"}
    if request.query.get("thumb")=="1":
        if row["filename"]:
            image = row["image"]
        else:
            import io
            image = await asyncio.to_thread(review_media.thumbnail, io.BytesIO(row["image"]))
        return web.Response(body=image, content_type="image/jpeg", headers=headers)
    if row["filename"]:
        headers["Content-Type"] = "video/mp4" if row["kind"]=="video" else "image/jpeg"
        return web.FileResponse(review_media.root()/row["filename"], headers=headers)
    return web.Response(body=row["image"], content_type="image/jpeg", headers=headers)


async def reply_review(request):
    admin(request)
    ref = request.match_info["id"]
    data = await payload(request)
    delete = data.get("delete") is True
    body = data.get("body")
    if not delete and (not isinstance(body,str) or not 1<=len(body.strip())<=REVIEW_BODY_LIMIT):
        raise web.HTTPBadRequest(text=f"Напишите ответ до {REVIEW_BODY_LIMIT} символов.")
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("""SELECT 1 FROM reviews r JOIN live_orders o ON o.id=r.order_id
                             WHERE r.order_id=? AND r.state='published'""", (ref,)).fetchone():
            raise web.HTTPConflict(text="Отзыв недоступен.")
        previous = db.execute("SELECT created,revision FROM review_replies WHERE order_id=?", (ref,)).fetchone()
        if data.get("revision") != (previous["revision"] if previous else None) or (delete and not previous):
            raise web.HTTPConflict(text="Ответ уже изменился. Откройте раздел «Отзывы» заново.")
        if delete:
            db.execute("DELETE FROM review_replies WHERE order_id=?", (ref,))
            return web.json_response({"reply":None})
        now = int(time.time())
        reply = dict(body=body.strip(), created=previous["created"] if previous else now,
                     updated=now, revision=uuid.uuid4().hex)
        db.execute("""INSERT OR REPLACE INTO review_replies(order_id,body,created,updated,revision)
                      VALUES(:ref,:body,:created,:updated,:revision)""", dict(reply,ref=ref))
    return web.json_response({"reply":reply})


async def moderate_review(request):
    admin(request)
    decision = (await payload(request)).get("decision")
    if decision == "delete":
        ref = request.match_info["id"]
        with closing(database.get_connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("""UPDATE reviews SET state='deleted',name=NULL,body=NULL,rating=NULL,sent=1
                WHERE order_id=? AND state='published' AND order_id IN (SELECT id FROM live_orders)""",(ref,)).rowcount:
                raise web.HTTPConflict(text="Отзыв уже недоступен.")
            review_media.remove(db, ref)
        return web.json_response({"ok": True})
    if decision not in ("published", "rejected"):
        raise web.HTTPBadRequest()
    ref = request.match_info["id"]
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""SELECT r.state,o.user_id FROM reviews r JOIN live_orders o
            ON o.id=r.order_id WHERE r.order_id=? AND (o.user_id>0 OR o.user_id<=-2305843009213693952)""", (ref,)).fetchone()
        if not row or row["state"] not in ("pending", decision):
            raise web.HTTPConflict(text="Отзыв недоступен.")
        if row["state"] == "pending":
            if decision == "published":
                code = "KROOG-" + uuid.uuid4().hex[:14].upper()
                reward = dict(code=code, percent=5, max_uses=1)
                if row["user_id"]>0:
                    promo = promotions.create(db, dict(reward,user_id=row["user_id"]))
                else:
                    recipient = promo_recipients.Recipient(row["user_id"],"Отзыв · сайт","Профиль на сайте")
                    promo = promotions.create(db,reward,recipient=recipient)
                db.execute("UPDATE reviews SET state='published',promo_id=?,sent=0,attempt=0 WHERE order_id=?", (promo, ref))
            else:
                review_media.remove(db, ref)
                db.execute("UPDATE reviews SET state='rejected',name=NULL,body=NULL,sent=1 WHERE order_id=?", (ref,))
    return web.json_response({"ok": True})


async def review_notifications(bot):
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
    from urllib.parse import urlencode, urlunsplit
    now = int(time.time())
    with closing(database.get_connection()) as db:
        rows = db.execute("""SELECT r.order_id,r.state,o.user_id,p.code,o.completed_no FROM reviews r
            JOIN live_orders o ON o.id=r.order_id LEFT JOIN promotions p ON p.id=r.promo_id
            WHERE r.sent=0 AND r.attempt<=? AND o.cancelled=0
            AND (o.user_id>0 OR (r.state='pending' AND o.user_id<=-2305843009213693952))
            AND (r.state!='published' OR (p.active=1 AND p.expires_at>?))
            ORDER BY r.attempt,r.order_id LIMIT 20""", (now-300,now)).fetchall()
    for row in rows:
        ref, state, target, code, number = row
        with closing(database.get_connection()) as db, db:
            if not db.execute("UPDATE reviews SET attempt=? WHERE order_id=? AND state=? AND sent=0 AND attempt<=?",
                              (now,ref,state,now-300)).rowcount:
                continue
        markup = None
        if state == "published":
            message = f"Спасибо за отзыв! Мы его опубликовали. Ваш личный промокод на скидку 5% на следующий заказ — {code}. Действует один раз в течение 90 дней с публикации. Промокод также можно найти в разделе «Мой профиль»."
        else:
            if state == "pending":
                target = config.ADMIN_ID
                label = "№"+str(number) if number else numbering.code(ref)
                message = f"Новый отзыв о заказе {label} ждёт проверки."
                title, key = "Проверить отзыв", "moderate"
            else:
                message = f"Спасибо, что выбрали KROOG!\n\nПоделитесь впечатлениями о пластинке. После публикации отзыва пришлём промокод на скидку 5% на следующий заказ."
                title, key = "Оставить отзыв", "review"
            parts = urlsplit(config.MINIAPP_URL)
            query = dict(parse_qsl(parts.query))
            query[key] = ref
            url = urlunsplit(parts._replace(query=urlencode(query)))
            markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=title, web_app=WebAppInfo(url=url))]])
        try:
            await bot.send_message(target, message, parse_mode=None, reply_markup=markup)
        except Exception as exc:
            logging.warning("Review notice %s %s pending (%s)", ref, state, type(exc).__name__)
            continue
        with closing(database.get_connection()) as db, db:
            db.execute("UPDATE reviews SET sent=1 WHERE order_id=? AND state=?", (ref,state))


async def notify_arrivals(bot):
    """One requested availability notice per verified subscription."""
    now=int(time.time())
    with closing(database.get_connection()) as db:
        ids=db.execute("""SELECT q.id FROM shop_inquiries q JOIN catalog_colors c ON q.color_id=c.id
            WHERE q.arrival=0 AND q.deleted_at IS NULL AND q.retry_at<=? AND c.stock>0
            AND q.created_at>datetime('now','-90 days') ORDER BY q.id LIMIT 10""",(now,)).fetchall()
    for entry in ids:
        with closing(database.get_connection()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("""SELECT q.*,c.name FROM shop_inquiries q JOIN catalog_colors c ON q.color_id=c.id
                WHERE q.id=? AND q.arrival=0 AND q.deleted_at IS NULL AND q.retry_at<=? AND c.stock>0""",
                (entry["id"],now)).fetchone()
            if not row:
                continue
            db.execute("UPDATE shop_inquiries SET retry_at=? WHERE id=?",(now+900,row["id"]))
        message=f'В «Круге» появился винил цвета «{row["name"]}». Заказать пластинку можно на https://kroogvinyl.ru/ или в Mini App. Цвет не зарезервирован.'
        try:
            if row["user_id"]>0:
                await bot.send_message(row["user_id"],message,parse_mode=None)
            else:
                await asyncio.to_thread(verification.mail_message,row["contact"],"Круг · винил в наличии",message)
        except Exception as exc:
            logging.warning("Restock %s pending (%s)",row["id"],type(exc).__name__)
            continue
        with closing(database.get_connection()) as db,db:
            db.execute("UPDATE shop_inquiries SET arrival=? WHERE id=? AND deleted_at IS NULL",(int(time.time()),row["id"]))


async def notify_orders(bot):
    while True:
        try:
            await notify_once(bot)
            await review_notifications(bot)
            await profiles.notify(bot)
            await promo_recipients.notify_claimed(bot)
            await robopay.notify(bot)
            await notify_arrivals(bot)
        except Exception as exc:
            logging.warning("Notification worker will retry (%s)", type(exc).__name__)
        await asyncio.sleep(5)


def builder_module():
    """Reuse the print studio in the buyer's page without a frame or extra requests."""
    folder = APP / "assets" / "studio"
    page = (folder / "index.html").read_text(encoding="utf-8")
    style, body = page.split("<style>", 1)[1].split("</style>", 1)
    style = style.replace(":root", ":host").replace("body{", ":host{")
    markup = "<style>" + style + "</style>" + body.split("<script", 1)[0]
    sources = [(folder / (name + ".js")).read_text(encoding="utf-8")
               for name in ("print", "preview", "studio", "export", "bridge")]
    return ("""function draftOperation(key,remove){
  return new Promise((resolve,reject)=>{
    const req=indexedDB.open('KroogPreview',1);
    req.onupgradeneeded=()=>req.result.createObjectStore('projects');
    req.onerror=()=>reject(req.error);
    req.onsuccess=()=>{
      const db=req.result,tx=db.transaction('projects',remove?'readwrite':'readonly');
      const store=tx.objectStore('projects'),check=remove==="read"?store.get(key):remove?store.delete(key):store.count(key);
      tx.oncomplete=()=>resolve(remove==="read"?check.result:check.result>0);
      tx.onabort=()=>reject(tx.error);
      db.close()
    }
  })
}
export function readDraft(key){return draftOperation(key,"read")}
export function hasDraft(key){return draftOperation(key,false)}
export function deleteDraft(key){return draftOperation(key,true)}
""" + "export function createStudio(host, config){\n"
            "const mount={...config,root:host.shadowRoot||host.attachShadow({mode:'open'})};\n"
            "mount.root.innerHTML=" + json.dumps(markup, ensure_ascii=False) + ";\n"
            + "\n;\n".join(sources) + "\nreturn studioAPI;\n}").encode()


def application(bot=None, *, website=None):
    app = web.Application(client_max_size=90 * 1024 * 1024, middlewares=[website, api_security] if website else [api_security])
    if bot is not None:
        app[promo_recipients.BOT] = bot
    if not website:
        browser_downloads.install(app, admin, serve_order_file)
        app.cleanup_ctx.append(reservation_worker)
        app.cleanup_ctx.append(privacy_worker)
        if bot is not None and os.getenv("KROOG_WEB_SECRET"):
            app.cleanup_ctx.append(recovery.worker)
        if bot is not None:
            app.cleanup_ctx.append(receipts.worker)
            app.cleanup_ctx.append(yk.worker)
    @lru_cache(maxsize=10)
    def packed(data):
        return gzip.compress(data, compresslevel=6, mtime=0)

    def startup_response(request, data, mime, cache):
        headers = {"Vary":"Accept-Encoding", "Cache-Control":cache}
        if re.search(r"(?:^|,)\s*gzip\s*(?:,|$)", request.headers.get("Accept-Encoding",""), re.I):
            data = packed(data)
            headers["Content-Encoding"] = "gzip"
        return web.Response(body=data, content_type=mime, charset="utf-8", headers=headers)

    async def home(request):
        # Telegram WebView and proxy caches must not keep obsolete app HTML.
        html = (APP / "index.html").read_text(encoding="utf-8")
        with closing(database.get_connection()) as db:
            html = html.replace('data-order-base="0"', f'data-order-base="{numbering.offset(db)}"')
        if website:
            html = html.replace("<body ", '<body data-website="true" ')
            html = re.sub(r'<script>[^<]*telegram[.]org/[^<]*</script>', "", html)
            html = html.replace("Telegram username для связи", "Электронная почта для связи")
            html = html.replace('minlength="5" maxlength="33" placeholder="@username" autocomplete="off"',
                                'type="email" maxlength="254" placeholder="mail@example.ru" autocomplete="email"')
            html = html.replace(' pattern="@?[A-Za-z][A-Za-z0-9_]{4,31}"', "")
        commit = os.getenv("KROOG_COMMIT", "")
        if re.fullmatch(r"[0-9a-f]{40}", commit):
            html = re.sub(r'(/assets/[^"<>?]+\.(?:css|js))(?:\?v=[^"<>]*)?',
                          lambda match: match[1] + "?v=" + commit, html)
        page = startup_response(request,html.encode(),"text/html","no-store, no-cache, must-revalidate")
        page.headers.update({
            "Pragma": "no-cache",
            "Expires": "0",
        })
        return page

    scripts = {name:(APP/"assets"/name).read_bytes() for name in
               ("cdek.js","vinyl.js","shop.js","shop.css","ambient.js","brand.css","typography.js")}

    scripts["builder.js"] = builder_module()

    async def startup_asset(request):
        name = request.path.rsplit("/",1)[1]
        mime = "text/css" if name.endswith(".css") else "application/javascript"
        return startup_response(request,scripts[name],mime,"public, max-age=86400")

    for name in scripts:
        app.router.add_get("/assets/"+name, startup_asset)

    async def version(request):
        return web.json_response({"release": RELEASE}, headers={"Cache-Control":"no-store"})

    app.router.add_get("/version.json", version)

    async def release(request):
        with closing(database.get_connection()) as db:
            online=yk.ready(db)
        status = {"enabled": False}
        status_path = os.getenv("KROOG_DEPLOY_STATUS")
        if status_path:
            try:
                saved = json.loads(Path(status_path).read_text(encoding="utf-8"))
                status = {key: saved[key] for key in (
                    "enabled", "interval_seconds", "phase", "current_sha",
                    "candidate_sha", "last_checked", "error") if key in saved}
            except (OSError, ValueError, TypeError):
                status = {"enabled": True, "phase": "status_unavailable"}
        return web.json_response({"release": RELEASE, "mail_ready":verification.mail_ready, "postal_checkout":postal_checkout.connected(), "ozon_checkout":ozon_checkout.ready(),"backup_verified":recovery.healthy(),"online_payment":online,"pickup_directory":ozon_delivery.health(),
                                  "commit": status.get("current_sha", os.getenv("KROOG_COMMIT")),
                                  "autodeploy": status}, headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
        })
    async def offer(request):
        return web.FileResponse(APP / "offer.html", headers={"Cache-Control": "no-store",
                                "X-Content-Type-Options": "nosniff"})

    async def privacy(request):
        return web.FileResponse(APP / "privacy.html", headers={"Cache-Control": "no-store",
                                "X-Content-Type-Options": "nosniff"})

    app.router.add_post(r"/api/orders/{id:\d+}/pickup", set_pickup)
    app.router.add_post(r"/api/orders/{id:\d+}/hide", hide_order)
    app.router.add_get("/api/reviews", review_list)
    app.router.add_post(r"/api/review-upload/{id:\d+}", review_upload)
    app.router.add_post(r"/api/reviews/{id:\d+}/reply", reply_review)
    app.router.add_get(r"/review-media/{id:\d+}", review_photo)
    app.router.add_get(r"/api/reviews/{id:\d+}", review_form)
    app.router.add_post(r"/api/reviews/{id:\d+}", review_form)
    app.router.add_post(r"/api/reviews/{id:\d+}/moderate", moderate_review)
    app.router.add_get(r"/api/review-photo/{id:\d+}", review_photo)
    app.router.add_get("/", home)
    app.router.add_get("/privacy", privacy)
    app.router.add_get("/offer", offer)
    if website:
        app.router.add_post("/robokassa/result",robopay.result)
        app.router.add_post("/robokassa/start",robopay.start)
        for path in ("pay","success","fail"):
            app.router.add_get("/robokassa/"+path,robopay.page)
    app.router.add_post("/api/npd",npd_client.configure)
    app.router.add_post(r"/api/orders/{id:\d+}/receipt",receipts.action)
    app.router.add_post("/api/robokassa/test",robopay.issue)
    app.router.add_post("/api/checkout",yk.configure)
    app.router.add_post(r"/api/orders/{id:\d+}/invoice",yk.issue)
    if website and os.getenv("KROOG_COMMIT"):
        app.cleanup_ctx.append(cdek.worker)
        app.cleanup_ctx.append(cdek_shipping.monitor)
        app.cleanup_ctx.append(ozon_delivery.worker)
        app.cleanup_ctx.append(ozon_checkout.monitor)
    app.router.add_post("/api/ozon/buyer",ozon_checkout.buyer)
    app.router.add_post(r"/api/orders/{id:\d+}/ozon",ozon_checkout.manage)
    app.router.add_post("/api/delivery-balances", delivery_balances.manage)
    app.router.add_post("/api/ozon/setup", ozon_delivery.setup_app)
    app.router.add_post(r"/api/orders/{id:\d+}/cdek",cdek_shipping.manage)
    app.router.add_post("/api/cdek/setup",cdek_setup.setup)
    app.router.add_post("/api/mail/setup",verification.setup_mail)
    if not website and bot is not None and os.getenv("KROOG_WEB_ENABLED") == "1":
        app.cleanup_ctx.append(verification.check_outgoing_mail)
    app.router.add_post("/api/cdek/buyer",cdek.buyer)
    app.router.add_post("/api/postal/buyer",postal_checkout.buyer)
    app.router.add_post("/api/backups",recovery.handle)
    app.router.add_post("/api/labels",print_labels.handle)
    app.router.add_post(r"/api/orders/{id:\d+}/postal",ozon_checkout.manage)
    app.router.add_post("/api/postal/setup", postal_setup.setup)
    app.router.add_post("/api/postal/quote", postal_quote)
    app.router.add_get("/cdek/status",cdek.status)
    app.router.add_post(r"/api/delivery/{id:\d+}/cdek",cdek.lookup)
    app.router.add_post(r"/api/orders/{id:\d+}/package",cdek.package)
    app.router.add_get(r"/api/delivery/{id:\d+}", customer_delivery)
    app.router.add_post(r"/api/delivery/{id:\d+}", customer_delivery)
    app.router.add_get(r"/api/orders/{id:\d+}/delivery", manager_delivery)
    app.router.add_post(r"/api/orders/{id:\d+}/delivery", manager_delivery)
    app.router.add_get("/api/release", release)
    app.router.add_get("/api/catalog", catalog)
    app.router.add_get("/api/finance", finance.endpoint)
    app.router.add_post("/api/finance", finance.endpoint)
    async def avatar(request):
        uid = identity(request)["id"]
        limit_requests(uid, "avatar", 12)
        if bot is None:
            raise web.HTTPNotFound()
        try:
            async with asyncio.timeout(9):
                # Telegram may expose a public fallback photo only on ChatFullInfo.
                async def current_photo():
                    chat = await bot.get_chat(chat_id=uid)
                    return chat.photo.small_file_id if chat.photo else None

                async def listed_photo():
                    photos = await bot.get_user_profile_photos(user_id=uid, limit=1)
                    if photos.photos and photos.photos[0]:
                        return photos.photos[0][0].file_id

                for lookup in (current_photo, listed_photo):
                    try:
                        async with asyncio.timeout(4):
                            file_id = await lookup()
                            if file_id:
                                stream = await bot.download(file_id)
                                image = stream.getvalue()
                                if image.startswith(b"\xff\xd8\xff"):
                                    return web.Response(body=image, content_type="image/jpeg")
                    except Exception as exc:
                        logging.info("Avatar lookup failed (%s)", type(exc).__name__)
        except Exception as exc:
            logging.info("Avatar unavailable (%s)", type(exc).__name__)
        raise web.HTTPNotFound()

    app.router.add_get("/api/avatar", avatar)
    app.router.add_get("/api/profile", my_profile)
    app.router.add_post("/api/profile", my_profile)
    app.router.add_post(r"/api/orders/{id:\d+}/stage", advance_order)
    app.router.add_get("/api/orders", manager_orders)
    app.router.add_post("/api/orders", place)
    app.router.add_post("/api/order-upload", upload_part)
    drafts.routes(app)
    if not website:
        app.router.add_post("/api/link-email/send",verification.pair_email)
        app.router.add_post("/api/link-email/check",verification.pair_email)
    app.router.add_post("/api/pair", verification.pair)
    app.router.add_post(r"/api/orders/{id:[0-9]+}/withdraw", withdraw)
    app.router.add_post("/api/quote", quote_order)
    app.router.add_get("/api/promos", manage_promos)
    app.router.add_get("/api/promo-codes", available_promos)
    if website:
        app.router.add_post("/api/promo-codes/add", add_site_promo)
        app.router.add_get("/api/telegram-link",account_links.website_link,allow_head=False)
        app.router.add_post("/api/telegram-link",account_links.website_link)
    app.router.add_post("/api/promos", manage_promos)
    app.router.add_post("/api/promos/recipient", manage_promos)
    app.router.add_post(r"/api/promos/{id:\d+}", manage_promos)
    app.router.add_get("/api/inquiries", manager_inquiries)
    app.router.add_post("/api/inquiries", inquiry)
    app.router.add_post(r"/api/inquiries/{id:\d+}/delete", delete_inquiry)
    app.router.add_post("/api/orders/cancel-tests", cancel_test_orders)
    app.router.add_post("/api/stock", stock)
    app.router.add_get("/api/orders/0", print_proof)
    app.router.add_get(r"/api/orders/{id:\d+}", manager_order)
    app.router.add_post(r"/api/orders/{id:\d+}/cancel", manager_order)
    app.router.add_post(r"/api/orders/{id:\d+}/made", set_made)
    app.router.add_post(r"/api/orders/{id:\d+}/defer", defer_payment)
    app.router.add_post(r"/api/orders/{id:\d+}/reservation", reservations.change_hold)
    app.router.add_post(r"/api/orders/{id:\d+}/paid", mark_paid)
    app.router.add_post(r"/api/orders/{id:\d+}/complete", complete_order)
    app.router.add_post(r"/api/orders/{id:\d+}/privacy", order_privacy)
    app.router.add_get("/api/privacy/journal", privacy_journal)
    app.router.add_get(r"/api/orders/{id:\d+}/artwork/{field}", download_artwork)
    app.router.add_static("/assets", APP / "assets")
    app.router.add_static("/photos", PHOTOS)
    app.router.add_static("/templates", ROOT / "templates")
    return app
