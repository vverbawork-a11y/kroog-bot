"""Durable receipts for retail orders. Direct sales and YooKassa use the local NPD issuer.

A committed 'issuing' marker precedes the tax request. A timeout or a crash
beyond this boundary leads to read-only reconciliation, never another sale.
Sending and re-sending a receipt are separate, independent operations.
"""
import asyncio
from contextlib import closing, suppress
from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
import logging
import re
import time

from aiohttp import web

import database
import numbering
import finance
import npd_client as npd
import verification

STATES = {
    "queued_browser": "Ждём программу авточеков",
    "filling_browser": "Проверяем данные чека",
    "issuing_browser": "Ждём подтверждение «Моего налога»",
    "external": "ЮKassa · прикрепи готовый чек",
    "sber": "Перевод на Сбер · проверь чек",
    "new": "Готовим чек",
    "auth": "Проверь подключение «Моего налога»",
    "issuing": "Ждём ответ ФНС",
    "lookup": "Ищем готовый чек в ФНС",
    "review": "Нужна сверка с «Моим налогом»",
    "deliver": "Чек готов, отправляем",
    "sending": "Отправляем чек",
    "failed": "Чек готов, проверь доставку",
    "sent": "Чек отправлен",
    "provider": "Отправка чека на почту через Робокассу",
    "hold": "Автоматическая обработка остановлена",
}
RID = re.compile(r"[A-Za-z0-9_-]{6,64}")


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS fiscal_receipts(
        ref INTEGER PRIMARY KEY, source TEXT NOT NULL CHECK(source IN ('manual','rk')),
        amount INTEGER NOT NULL CHECK(amount>0), paid INTEGER NOT NULL,
        title TEXT NOT NULL, state TEXT NOT NULL, receipt TEXT UNIQUE,
        attempts INTEGER DEFAULT 0, due INTEGER NOT NULL DEFAULT 0, sent INTEGER)""")
    db.execute("CREATE INDEX IF NOT EXISTS fiscal_due ON fiscal_receipts(state,due)")
    if "sber" not in {r[1] for r in db.execute("PRAGMA table_info(fiscal_receipts)")}:
        db.execute("ALTER TABLE fiscal_receipts ADD COLUMN sber INTEGER NOT NULL DEFAULT 0")
    # Keep the original CHECK constraint. "manual" denotes our own NPD issuer.
    if "yk_payment_id" not in {r[1] for r in db.execute("PRAGMA table_info(fiscal_receipts)")}:
        db.execute("ALTER TABLE fiscal_receipts ADD COLUMN yk_payment_id TEXT")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS fiscal_yk ON fiscal_receipts(yk_payment_id)")


def summary():
    import robopay
    with closing(database.get_connection()) as db:
        issues = db.execute("""SELECT f.ref, o.display_no, f.state FROM fiscal_receipts f
                        JOIN live_orders o ON o.id=f.ref WHERE f.state IN ('auth','review','failed','external')
                        AND NOT o.cancelled AND o.personal_erased_at IS NULL ORDER BY f.paid LIMIT 20""")
        return dict(connected=npd.path().is_file(), rk=robopay.settings()[1],
                    problems=[dict(id=r[0],number=numbering.code(r[0]),note=STATES[r[2]]) for r in issues])


def pause():
    with closing(database.get_connection()) as db, db:
        db.execute("UPDATE fiscal_receipts SET state='auth' WHERE state='new'")
        db.execute("UPDATE fiscal_receipts SET state='review' WHERE state='lookup'")


def name(number):
    return f"Изготовление виниловых пластинок по индивидуальному заказу {number}"


def enqueue(db, row, source, *, sber=False, payment_id=None, external=False, browser=False):
    # Caller has just set paid_at in the SAME write transaction.
    total = finance.cents(json.loads(row["details"]).get("total") or 0)
    if not total or row["paid_at"] is not None:
        return
    connected = npd.path().is_file()
    if source=="yk":
        if not payment_id or sber or (external and browser):
            raise ValueError("Missing YooKassa payment")
        state="external" if external else ("new" if connected else "auth")
        if browser:
            state="queued_browser"
        db.execute("""INSERT INTO fiscal_receipts(ref,source,amount,paid,title,state,yk_payment_id)
                    SELECT id,'manual',?,paid_at,?,?,? FROM live_orders WHERE id=? AND paid_at IS NOT NULL
                    AND cancelled=0 AND personal_erased_at IS NULL""",
                    (total,name(numbering.code(row["id"])),state,payment_id,row["id"]))
        return
    if source == "manual" and not connected and not sber:
        return
    # A card transfer can be recorded before a bank receipt is available.
    # This state is never claimed for income registration or automated matching.
    if source == "manual":
        state = "sber" if sber else "new"
    else:
        state = "lookup" if connected else "provider"
    db.execute("""INSERT OR IGNORE INTO fiscal_receipts(ref,source,amount,paid,title,state,sber)
                  SELECT id,?,?,paid_at,?,?,? FROM live_orders WHERE id=? AND paid_at IS NOT NULL
                  AND cancelled=0 AND personal_erased_at IS NULL""",
               (source,total,name(numbering.code(row["id"])),state,int(sber),row["id"]))


def url(rid):
    if rid and RID.fullmatch(rid):
        return f"{npd.BASE}v1/receipt/{npd.SELLER}/{rid}/print"


def view(db, ref):
    r = db.execute("SELECT * FROM fiscal_receipts WHERE ref=?", (ref,)).fetchone()
    if r:
        return dict(source="yk" if r["yk_payment_id"] else r["source"], sber=bool(r["sber"]), state=r["state"], note=STATES[r["state"]],
                    link=url(r["receipt"]), sent=r["sent"])


def sale(job, details):
    amount = job["amount"]
    shipping = finance.delivery_fee(details)
    if not 0 <= shipping < amount:
        raise ValueError("Invalid breakdown")
    lines = [dict(name=job["title"], quantity=1, amount=(amount-shipping)/100)]
    if shipping:
        carrier = {"cdek":"СДЭК", "postal":"Почтой России", "ozon":"Ozon"}.get(details.get("carrier"),"")
        lines.append(dict(name=("Доставка "+carrier).strip(), quantity=1, amount=shipping/100))
    return dict(operationTime=npd.stamp(job["paid"]), requestTime=npd.stamp(time.time()),
                services=lines, totalAmount=f"{Decimal(amount)/100:.2f}",
                client=dict(contactPhone=None, displayName=None, incomeType="FROM_INDIVIDUAL", inn=None),
                paymentType="CASH", ignoreMaxTotalIncomeRestriction=False)


async def find_receipt(job, token):
    # Never match a customer's fiscal link by amount alone. Keep only the ID.
    window = 3600
    result = await npd.call("v1/incomes", token=token, query={
        "from":npd.stamp(job["paid"]-window), "to":npd.stamp(min(time.time(),job["paid"]+window)),
        "limit":100, "offset":0})
    if result.get("hasMore") or not isinstance(result.get("content"),list):
        raise npd.Unavailable()
    matches = set()
    for entry in result["content"]:
        if not isinstance(entry,dict) or entry.get("cancellationInfo"):
            continue
        names = [s.get("name") for s in entry.get("services") or [] if isinstance(s,dict)]
        if job["title"] not in names and entry.get("name") != job["title"]:
            continue
        try:
            occurred = datetime.fromisoformat(entry["operationTime"].replace("Z","+00:00"))
            if not occurred.tzinfo or abs(occurred.timestamp()-job["paid"]) > window:
                continue
            if Decimal(str(entry["totalAmount"]))*100 != job["amount"]:
                continue
        except (KeyError, AttributeError, ValueError, InvalidOperation):
            continue
        rid = entry.get("approvedReceiptUuid")
        if isinstance(rid,str) and RID.fullmatch(rid):
            matches.add(rid)
    return next(iter(matches)) if len(matches)==1 else None


def eligible(db, job):
    row = db.execute("""SELECT * FROM live_orders WHERE id=? AND cancelled=0
                      AND paid_at=? AND personal_erased_at IS NULL""",(job["ref"],job["paid"])).fetchone()
    if not row or finance.cents(json.loads(row["details"])["total"]) != job["amount"]:
        return None
    import robopay
    if job["yk_payment_id"]:
        if not db.execute("""SELECT 1 FROM yk_invoice WHERE ref=? AND payment_id=?
                         AND state='paid' AND amount=?""",
                         (job["ref"],job["yk_payment_id"],job["amount"])).fetchone():
            return None
    inv = robopay.invoice(db,job["ref"])
    if (inv and inv["state"]=="review") or bool(inv and inv["state"]=="paid") != (job["source"]=="rk"):
        return None
    return row


def move(job, state, *, rid=None, wait=0, attempts=0):
    now = int(time.time())
    with closing(database.get_connection()) as db, db:
        return db.execute("""UPDATE fiscal_receipts SET state=?, receipt=COALESCE(?,receipt),
                     due=?, attempts=?,sent=CASE WHEN ?='sent' THEN ? ELSE sent END
                     WHERE ref=? AND state=? AND due=?""",
                     (state,rid,now+wait,attempts,state,now,job["ref"],job["state"],job["due"])).rowcount


def claim():
    now = int(time.time())
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        # Lost response or process restart. Never replay the non-idempotent call.
        db.execute("UPDATE fiscal_receipts SET state='lookup' WHERE state='issuing' AND due<=?",(now,))
        db.execute("UPDATE fiscal_receipts SET state='failed' WHERE state='sending' AND due<=?",(now,))
        job = db.execute("""SELECT * FROM fiscal_receipts WHERE state IN ('new','lookup','deliver')
                         AND due<=? ORDER BY due,ref LIMIT 1""",(now,)).fetchone()
        if not job:
            return None
        row = eligible(db,job)
        if not row:
            db.execute("UPDATE fiscal_receipts SET state='hold' WHERE ref=?",(job["ref"],))
            return None
        state = "sending" if job["state"]=="deliver" else job["state"]
        db.execute("UPDATE fiscal_receipts SET state=?,due=? WHERE ref=?",(state,now+90,job["ref"]))
        return dict(job, state=state, due=now+90),row


async def deliver(bot, job, row):
    link = url(job["receipt"])
    if not link:
        move(job,"review")
        return
    body = f'Круг · заказ {numbering.label(row)}\nЧек на {job["amount"]/100:.2f} ₽\n{link}'
    uid = row["user_id"]
    try:
        if uid > 0:
            await bot.send_message(uid, body, parse_mode=None, disable_web_page_preview=True)
        elif uid <= -(1<<61):
            from website import contact
            email = contact(json.loads(row["details"]))
            await asyncio.to_thread(verification.mail_message,email,
                                    f'Круг · чек по заказу {numbering.label(row)}',body)
        else:
            move(job,"hold")
            return
    except Exception:
        count = job["attempts"]+1
        move(job,"deliver" if count<3 else "failed",wait=60*count,attempts=count)
        return
    move(job,"sent")


async def process(bot):
    picked = claim()
    if not picked:
        return
    job,row = picked
    if job["state"]=="sending":
        await deliver(bot,job,row)
        return
    if job["sber"]:
        move(job,"hold")
        return
    async with npd.LOCK:
        try:
            token = await npd.access()
        except (npd.Unavailable,OSError):
            move(job,"auth" if job["state"]=="new" else "review")
            return
        if job["state"]=="lookup":
            try:
                rid = await find_receipt(job,token)
            except npd.Reconnect:
                npd.expire()
                rid = None
            except npd.Unavailable:
                rid = None
            if rid:
                # Robokassa already sends its own email. Only mirror to Telegram.
                state = "provider" if job["source"]=="rk" and row["user_id"]<0 else "deliver"
                move(job,state,rid=rid)
            else:
                n = job["attempts"]
                delays = (10,30,120,300,900)
                move(job,"lookup" if n<len(delays) else "review",
                     wait=delays[n] if n<len(delays) else 0,attempts=n+1)
            return
        if job["source"]!="manual" or job["state"]!="new" or job["receipt"]:
            move(job,"hold")
            return
        try:
            payload = sale(job,json.loads(row["details"]))
        except (ValueError, TypeError):
            move(job,"review")
            return
        with closing(database.get_connection()) as db:
            if not eligible(db,job):
                move(job,"hold")
                return
        if not move(job,"issuing",wait=90):
            return
        # On ambiguous failures only read back. No submission from the lookup branch.
        try:
            reply = await npd.call("v1/income",payload,token=token)
            rid = reply.get("approvedReceiptUuid")
        except npd.Reconnect:
            npd.expire()
            rid = None
        except npd.Unavailable:
            rid = None
        with closing(database.get_connection()) as db, db:
            ok = isinstance(rid,str) and RID.fullmatch(rid)
            db.execute("""UPDATE fiscal_receipts SET state=?,receipt=?,due=?
                          WHERE ref=? AND state='issuing'""",
                       ("deliver" if ok else "lookup",rid if ok else None,
                        0 if ok else int(time.time())+5,job["ref"]))


def check_bank_link(db, job, data, *, queue=False):
    """Check a receipt selected by the owner. Never request the URL or register a sale."""
    link = data.get("link")
    rid = link.strip().removesuffix("/print").rsplit("/",1)[-1] if isinstance(link,str) and len(link)<256 else ""
    if not rid or url(rid) != link.strip():
        raise web.HTTPBadRequest(text="Нужна прямая ссылка на чек мастерской из «Моего налога».")
    if type(data.get("amount")) is not int or data["amount"] != job["amount"]:
        raise web.HTTPConflict(text="Сумма заказа изменилась. Обнови карточку.")
    taken = db.execute("SELECT ref FROM fiscal_receipts WHERE lower(receipt)=lower(?)",(rid,)).fetchone()
    if taken and (queue or taken["ref"]!=job["ref"]):
        raise web.HTTPConflict(text="Этот чек уже привязан к заказу.")
    if not queue:
        return
    if data.get("checked") is not True:
        raise web.HTTPConflict(text="Сверь заказ, сумму и чек в «Моём налоге».")
    updated = db.execute("""UPDATE fiscal_receipts SET state='deliver',receipt=?,due=0,attempts=0
                         WHERE ref=? AND source='manual' AND state=? AND receipt IS NULL AND
                         ((sber=1 AND state='sber') OR (sber=0 AND yk_payment_id IS NOT NULL
                         AND state IN ('external','review','auth')))""",
                         (rid,job["ref"],job["state"])).rowcount
    if updated != 1:
        raise web.HTTPConflict(text="Проверь заказ и статус отправки чека.")


def dry_run(db, ref, data):
    """Owner-only preview. No order changes, fiscal submissions or delivery jobs."""
    row = db.execute("""SELECT * FROM live_orders WHERE id=? AND paid_at IS NOT NULL AND cancelled=0
                        AND personal_erased_at IS NULL""",(ref,)).fetchone()
    if not row:
        raise web.HTTPConflict(text="Для проверки нужен оплаченный заказ.")
    details=json.loads(row["details"])
    amount=finance.cents(details.get("total") or 0)
    if not amount:
        raise web.HTTPConflict(text="Проверь сумму заказа.")
    check_bank_link(db,dict(ref=ref,amount=amount),data)
    if row["user_id"]>0:
        channel="Telegram"
    elif row["user_id"]<=-(1<<61):
        from website import contact
        contact(details)
        channel="почта"
    else:
        raise web.HTTPConflict(text="Для заказа нет канала отправки.")
    return web.json_response({"preview":True,"channel":channel})


async def action(request):
    import shop
    shop.admin(request)
    data = await shop.payload(request)
    op = data.get("op")
    ref = int(request.match_info["id"])
    with closing(database.get_connection()) as db, db:
        if op=="preview_bank":
            return dry_run(db,ref,data)
        db.execute("BEGIN IMMEDIATE")
        job = db.execute("SELECT * FROM fiscal_receipts WHERE ref=?",(ref,)).fetchone()
        if not job or not eligible(db,job):
            raise web.HTTPConflict(text="Проверь заказ и статус платежа.")
        if op=="send_sber" and job["sber"] and job["source"]=="manual" and job["state"]=="sber" and not job["receipt"]:
            check_bank_link(db, job, data, queue=True)
            return web.json_response({"ok":True})
        elif op=="send_yk" and job["yk_payment_id"] and job["state"] in ("external","review","auth") and not job["receipt"]:
            check_bank_link(db,job,data,queue=True)
            return web.json_response({"ok":True})
        elif op=="resend" and job["receipt"] and job["state"] in ("sent","failed","provider"):
            target="deliver"
        elif job["sber"]:
            raise web.HTTPConflict(text="Перевод на Сбер. Новый чек в «Круге» не создаётся.")
        elif op=="lookup" and not job["receipt"] and job["state"] in ("review","provider") and npd.path().is_file():
            target="lookup"
        elif op=="resume" and job["source"]=="manual" and job["state"]=="auth" and npd.path().is_file():
            target="new"
        else:
            raise web.HTTPConflict(text="Обнови заказ и проверь подключение «Моего налога».")
        db.execute("UPDATE fiscal_receipts SET state=?,due=0,attempts=0 WHERE ref=?",(target,ref))
    return web.json_response({"ok":True})


async def worker(app):
    import promo_recipients
    async def loop():
        while True:
            try:
                await process(app[promo_recipients.BOT])
            except Exception as error:
                logging.warning("Receipt worker paused (%s)",type(error).__name__)
            await asyncio.sleep(2)
    task = asyncio.create_task(loop())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
