"""Private customer history, preferences and production progress."""
import asyncio
import json
import numbering
import re
import time
from contextlib import closing

from aiohttp import web

import database
import promotions
import account_links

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
        user_id INTEGER PRIMARY KEY, name TEXT, updates INTEGER NOT NULL DEFAULT 1)""")
    db.execute("""CREATE TABLE IF NOT EXISTS order_progress(
        order_id INTEGER, stage TEXT, changed INTEGER, sent INTEGER, attempt INTEGER DEFAULT 0,
        PRIMARY KEY(order_id, stage))""")
    db.execute("CREATE INDEX IF NOT EXISTS progress_pending ON order_progress(sent,attempt)")
    db.execute("""CREATE TRIGGER IF NOT EXISTS record_cancellation AFTER UPDATE OF cancelled ON shop_orders
        WHEN NEW.cancelled=1 AND OLD.cancelled=0 AND NEW.user_id>0
        BEGIN INSERT OR IGNORE INTO order_progress(order_id,stage,changed,sent)
        VALUES(NEW.id,'cancelled',strftime('%s','now'),COALESCE(
        (SELECT 1-updates FROM customer_profiles WHERE user_id=NEW.user_id),0)); END""")


def enabled(db, uid):
    row = db.execute("SELECT updates FROM customer_profiles WHERE user_id=?", (uid,)).fetchone()
    return not row or bool(row[0])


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
        db.execute("""INSERT INTO customer_profiles(user_id,name) VALUES(?,?)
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
    other=account_links.partner(db,uid)
    for p in db.execute("""SELECT * FROM promotions WHERE (user_id IN (?,?) OR web_recipient=? OR user_id IS NULL)
                         AND active=1 AND deleted_at IS NULL ORDER BY id DESC""",(uid,other,uid)):
        try:
            promotions.validate(db,p["code"],uid)
        except promotions.PromoError:
            continue
        codes.append(dict(code=p["code"],percent=p["percent"],expires_at=p["expires_at"],
                          personal=p["user_id"] is not None))
    return sorted(codes, key=lambda p: -p["percent"])


def read(db, user, before):
    uid = user["id"]
    other=account_links.shared(db,uid)
    saved = db.execute("SELECT name FROM customer_profiles WHERE user_id=?", (uid,)).fetchone()
    name = saved[0] if saved and saved[0] else user.get("first_name","")[:60]
    count, first = db.execute("""SELECT COALESCE(SUM(quantity),0),MIN(created_at)
        FROM live_orders WHERE user_id IN (?,?) AND cancelled=0 AND personal_erased_at IS NULL""",(uid,other)).fetchone()
    codes = active_codes(db, uid)
    linked=account_links.partner(db,uid) is not None
    if uid>0 and not linked:
        for item in codes:
            if item["personal"]:
                promo=db.execute("SELECT * FROM promotions WHERE code=? AND user_id=?",(item["code"],uid)).fetchone()
                if promo and (token:=promotions.site_pass(promo)):
                    item["site_pass"]=token
    orders = []
    rows = db.execute("""SELECT o.*,r.state AS review,r.rating,r.body FROM live_orders o
        LEFT JOIN reviews r ON r.order_id=o.id WHERE o.user_id IN (?,?) AND o.id<?
        AND o.personal_erased_at IS NULL ORDER BY o.id DESC LIMIT 21""",(uid,other,before)).fetchall()
    for row in rows[:20]:
        details = json.loads(row["details"])
        item = {key:row[key] for key in ("id","completed_no","created_at","quantity","pickup","paid_at","completed_at",
            "cancelled_at","review","rating","body","color_id")}
        item.update(deferred=bool(row["deferred_at"] and not row["paid_at"]),external=row["user_id"]!=uid,channel="Telegram" if row["user_id"]>0 else "Сайт",reserved=details.get("reserved",True),indefinite=bool(row["indefinite"]),expires_at=row["expires_at"])
        item.update({k:details.get(k) for k in ("carrier","pickup_payment","oz_fee","cdek_fee","color","rpm","total","label","rush","sleeve",
                                                 "tracklist_a","tracklist_b","durations")})
        orders.append(dict(item, stage=stage(db,row), history=progress(db,row)))
    return dict(name=name, updates=enabled(db,uid), count=count, first=first, codes=codes, linked=linked, shared=bool(other),
                orders=orders, before=orders[-1]["id"] if len(rows)>20 else None)


async def notify(bot):
    labels = dict(STAGES,paid="Оплачен",cancelled="Отменён")
    now = int(time.time())
    with closing(database.get_connection()) as db:
        pending = db.execute("""SELECT order_id,stage FROM order_progress
            WHERE sent=0 AND attempt<=? ORDER BY attempt,changed LIMIT 25""",(now-300,)).fetchall()
    for ref, key in pending:
        with closing(database.get_connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM live_orders WHERE id=?",(ref,)).fetchone()
            from cdek_shipping import view
            ship = view(db,ref) if key=="sent" else None
            mail = bool(ship and ship["track"] and row and row["user_id"]<=-(1<<61))
            if (not row or (row["user_id"]<=0 and not mail) or not enabled(db,row["user_id"])
                    or stage(db,row)!=key or (key=="paid" and not row["pickup"] and not json.loads(row["details"]).get("oz_fee"))):
                db.execute("UPDATE order_progress SET sent=1 WHERE order_id=? AND stage=?", (ref,key))
                continue
            if not db.execute("""UPDATE order_progress SET attempt=? WHERE order_id=? AND stage=?
                AND sent=0 AND attempt<=?""",(now,ref,key,now-300)).rowcount:
                continue
        try:
            message = f"Заказ {numbering.label(row)} · {labels[key]}"
            if ship and ship["track"]:
                amount = f"{ship['fee']/100:.2f}".replace(".",",").removesuffix(",00")
                message += f"\nСДЭК · трек-номер {ship['track']}"
                message += ("\nПри получении платить не нужно." if row["deferred_at"] and not row["paid_at"] else "\nДоставка уже оплачена." if json.loads(row["details"]).get("cdek_fee")
                            else f"\nПри получении только доставка · {amount} ₽")
            if mail:
                import verification
                await asyncio.to_thread(verification.mail_message, json.loads(row["details"])["contact"],
                                        f"Круг · Заказ {numbering.label(row)} отправлен", message)
            else:
                await bot.send_message(row["user_id"], message, parse_mode=None)
        except Exception:
            continue
        with closing(database.get_connection()) as db, db:
            db.execute("UPDATE order_progress SET sent=1 WHERE order_id=? AND stage=?", (ref,key))
