"""Private customer history, preferences and production progress."""
import json
import re
import time
from contextlib import closing

from aiohttp import web

import config
import database
import promotions

STAGES = {"production": "В производстве", "ready": "Заказ готов", "sent": "Отправлен"}
LIMITS = {33: 16, 45: 11}


def durations(data, rpm):
    result = []
    for side in "ab":
        value = data.get("duration_" + side, "")
        if value == "":
            result.append(None)
            continue
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,2}(:[0-5][0-9])?", value):
            raise web.HTTPBadRequest(text="Укажите время в формате ММ:СС.")
        minutes, _, seconds = value.partition(":")
        if int(minutes)*60 + int(seconds or 0) > LIMITS[rpm]*60:
            raise web.HTTPBadRequest(text=f"Сторона {side.upper()} превышает лимит {LIMITS[rpm]} минут.")
        result.append(value)
    return result


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS customer_profiles(
        user_id INTEGER PRIMARY KEY, name TEXT, updates INTEGER NOT NULL DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS order_progress(
        order_id INTEGER, stage TEXT, changed INTEGER, sent INTEGER, attempt INTEGER DEFAULT 0,
        PRIMARY KEY(order_id, stage))""")
    db.execute("CREATE INDEX IF NOT EXISTS progress_pending ON order_progress(sent,attempt)")
    db.execute("""CREATE TRIGGER IF NOT EXISTS record_cancellation AFTER UPDATE OF cancelled ON shop_orders
        WHEN NEW.cancelled=1 AND OLD.cancelled=0 AND NEW.user_id>0
        BEGIN INSERT OR IGNORE INTO order_progress(order_id,stage,changed,sent)
        VALUES(NEW.id,'cancelled',strftime('%s','now'),COALESCE(
        (SELECT 1-updates FROM customer_profiles WHERE user_id=NEW.user_id),1)); END""")


def enabled(db, uid):
    row = db.execute("SELECT updates FROM customer_profiles WHERE user_id=?", (uid,)).fetchone()
    return bool(row and row[0])


def record(db, row, stage):
    db.execute("""INSERT OR IGNORE INTO order_progress(order_id,stage,changed,sent)
        VALUES(?,?,?,?)""", (row["id"], stage, int(time.time()), int(not enabled(db,row["user_id"]))))


def progress(db, row):
    return [dict(x) for x in db.execute("""SELECT stage,changed FROM order_progress
        WHERE order_id=? ORDER BY changed,rowid""", (row["id"],))]


def stage(db, row):
    if row["cancelled"]:
        return "cancelled"
    if row["completed_at"]:
        return "completed"
    events = progress(db, row)
    return events[-1]["stage"] if events else ("paid" if row["paid_at"] else "waiting")


def save(db, uid, data):
    if "name" in data:
        name = data["name"]
        if not isinstance(name, str) or len(name)>60 or any(ord(c)<32 for c in name):
            raise web.HTTPBadRequest(text="Укажите имя до 60 символов.")
        db.execute("""INSERT INTO customer_profiles(user_id,name,updates) VALUES(?,?,0)
            ON CONFLICT(user_id) DO UPDATE SET name=excluded.name""", (uid,name.strip() or None))
    if "updates" in data:
        if type(data["updates"]) is not bool:
            raise web.HTTPBadRequest()
        db.execute("""INSERT INTO customer_profiles(user_id,updates) VALUES(?,?)
            ON CONFLICT(user_id) DO UPDATE SET updates=excluded.updates""",(uid,data["updates"]))
        if not data["updates"]:
            db.execute("""UPDATE order_progress SET sent=1 WHERE sent=0 AND order_id IN
                (SELECT id FROM live_orders WHERE user_id=?)""",(uid,))


def active_codes(db, uid):
    codes = []
    for p in db.execute("SELECT * FROM promotions WHERE user_id=? AND active=1 ORDER BY id DESC",(uid,)):
        try:
            promotions.validate(db,p["code"],uid)
        except promotions.PromoError:
            continue
        codes.append({k:p[k] for k in ("code","percent","expires_at")})
    return sorted(codes, key=lambda p: -p["percent"])


def notices(db, uid):
    """Build private updates from live records without retaining duplicate customer data."""
    return [dict(row) for row in db.execute("""
        WITH mine AS (SELECT * FROM live_orders WHERE user_id=? AND personal_erased_at IS NULL)
        SELECT id, 'created' kind, CAST(strftime('%s',created_at) AS INTEGER) at_time FROM mine
        UNION ALL SELECT o.id,p.stage,p.changed FROM mine o JOIN order_progress p ON p.order_id=o.id
        WHERE p.stage NOT IN ('cancelled','paid')
        UNION ALL SELECT id,'paid',paid_at FROM mine WHERE paid_at IS NOT NULL
        UNION ALL SELECT id,'completed',completed_at FROM mine WHERE completed_at IS NOT NULL
        UNION ALL SELECT id,'cancelled',cancelled_at FROM mine WHERE cancelled_at IS NOT NULL
        UNION ALL SELECT o.id,CASE WHEN d.fields IS NULL THEN 'delivery' ELSE 'saved' END,
            COALESCE(d.submitted_at,d.requested_at) FROM mine o JOIN shop_delivery d ON d.order_id=o.id
            WHERE o.cancelled=0 AND o.completed_at IS NULL AND o.paid_at IS NOT NULL
        UNION ALL SELECT o.id,r.state,COALESCE(p.created_at,r.submitted,o.completed_at)
            FROM mine o JOIN reviews r ON r.order_id=o.id LEFT JOIN promotions p ON r.promo_id=p.id
            WHERE o.cancelled=0 AND r.state IN ('invited','pending','published','rejected')
        ORDER BY at_time DESC,id DESC LIMIT 30""",(uid,))]


def read(db, user, before):
    uid = user["id"]
    saved = db.execute("SELECT name FROM customer_profiles WHERE user_id=?", (uid,)).fetchone()
    name = saved[0] if saved and saved[0] else user.get("first_name","")[:60]
    count, first = db.execute("""SELECT COALESCE(SUM(quantity),0),MIN(created_at)
        FROM live_orders WHERE user_id=? AND cancelled=0""",(uid,)).fetchone()
    codes = active_codes(db, uid)
    orders = []
    rows = db.execute("""SELECT o.*,r.state AS review,r.rating,r.body,
        (SELECT CASE WHEN d.fields IS NULL THEN 'request' ELSE 'saved' END
         FROM shop_delivery d WHERE d.order_id=o.id AND o.cancelled=0 AND o.completed_at IS NULL) AS delivery
        FROM live_orders o
        LEFT JOIN reviews r ON r.order_id=o.id WHERE o.user_id=? AND o.id<?
        AND o.personal_erased_at IS NULL ORDER BY o.id DESC LIMIT 21""",(uid,before)).fetchall()
    for row in rows[:20]:
        details = json.loads(row["details"])
        item = {key:row[key] for key in ("id","created_at","quantity","pickup","paid_at","completed_at",
            "cancelled_at","review","rating","body","color_id")}
        item.update(delivery=row["delivery"],reserved=details.get("reserved",True),expires_at=row["expires_at"])
        item.update({k:details.get(k) for k in ("color","rpm","total","label","rush","sleeve",
                                                 "tracklist_a","tracklist_b","durations")})
        orders.append(dict(item, stage=stage(db,row), history=progress(db,row)))
    return dict(name=name, notices=notices(db,uid) if before==9223372036854775807 else [], updates=enabled(db,uid), count=count, first=first, codes=codes,
                orders=orders, before=orders[-1]["id"] if len(rows)>20 else None)


async def signal(bot, target, *, manager=False):
    """Only the chat destination and a fixed link leave the application."""
    from urllib.parse import urlsplit, urlunsplit
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

    if not manager:
        if target <= 0:
            return
        with closing(database.get_connection()) as db:
            if not enabled(db, target):
                return
    message = "В «Круге» есть обновления."
    parts = urlsplit(config.MINIAPP_URL)
    route = "warehouse" if manager else "profile"
    url = urlunsplit(parts._replace(query="updates="+route, fragment=""))
    button = InlineKeyboardButton(text="Открыть обновления", web_app=WebAppInfo(url=url))
    try:
        await bot.send_message(target, message, parse_mode=None,
                               reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]))
    except TelegramBadRequest:
        await bot.send_message(target, message, parse_mode=None)


async def notify(bot):
    now = int(time.time())
    with closing(database.get_connection()) as db:
        pending = db.execute("""SELECT order_id,stage FROM order_progress
            WHERE sent=0 AND attempt<=? ORDER BY attempt,changed LIMIT 25""",(now-300,)).fetchall()
    for ref, key in pending:
        with closing(database.get_connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM live_orders WHERE id=?",(ref,)).fetchone()
            if (not row or row["user_id"]<=0 or not enabled(db,row["user_id"])
                    or stage(db,row)!=key or (key=="paid" and not row["pickup"])):
                db.execute("UPDATE order_progress SET sent=1 WHERE order_id=? AND stage=?", (ref,key))
                continue
            if not db.execute("""UPDATE order_progress SET attempt=? WHERE order_id=? AND stage=?
                AND sent=0 AND attempt<=?""",(now,ref,key,now-300)).rowcount:
                continue
        try:
            await signal(bot, row["user_id"])
        except Exception:
            continue
        with closing(database.get_connection()) as db, db:
            db.execute("UPDATE order_progress SET sent=1 WHERE order_id=? AND stage=?", (ref,key))
