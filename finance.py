"""Private management accounting. All money in integer kopecks, calendar in Moscow."""
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
import hmac
import json
import os
import re
from zoneinfo import ZoneInfo
from aiohttp import web
import config
import database
import numbering
import verification

MSK = ZoneInfo("Europe/Moscow")
LIMIT = 240000000
CATEGORIES = ("Материалы", "Упаковка", "Оборудование", "Сервисы", "Прочее")


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS finance_settings(
        id INTEGER PRIMARY KEY CHECK(id=1), base INTEGER, sleeve INTEGER, label INTEGER,
        owner_key TEXT, revision INTEGER NOT NULL DEFAULT 0)""")
    db.execute("INSERT OR IGNORE INTO finance_settings(id) VALUES(1)")
    db.execute("""CREATE TABLE IF NOT EXISTS finance_orders(
        ref INTEGER PRIMARY KEY, estimate INTEGER, actual INTEGER, rate INTEGER DEFAULT 4,
        shipping INTEGER DEFAULT 0, freight INTEGER DEFAULT 0, fee INTEGER DEFAULT 0,
        refund INTEGER DEFAULT 0, returned TEXT, revision INTEGER DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS finance_expenses(
        token TEXT PRIMARY KEY, day TEXT NOT NULL, category TEXT NOT NULL, amount INTEGER NOT NULL)""")
    snapshot(db)


def delivery_fee(details):
    """Freight already included in the buyer total, in kopecks."""
    return details.get("cdek_fee") or details.get("oz_fee",0)


def cents(value):
    return int((Decimal(str(value))*100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def snapshot(db, ref=None):
    cfg = db.execute("SELECT * FROM finance_settings").fetchone()
    if cfg["base"] is None:
        return
    sql = """SELECT o.id, o.quantity, o.details FROM live_orders o
             LEFT JOIN finance_orders f ON f.ref=o.id
             WHERE paid_at IS NOT NULL AND f.estimate IS NULL"""
    for order in db.execute(sql + (" AND o.id=?" if ref else ""), (ref,) if ref else ()):
        d = json.loads(order["details"])
        estimate = order["quantity"] * (cfg["base"] + sum(cfg[k] for k in ("sleeve","label") if d.get(k)))
        db.execute("""INSERT INTO finance_orders(ref,estimate) VALUES(?,?)
                      ON CONFLICT(ref) DO UPDATE SET estimate=excluded.estimate""", (order["id"],estimate))


def seed(costs):
    # One-time import of unit costs only. Never copy customer data from Sheets.
    with closing(database.get_connection()) as db, db:
        if db.execute("SELECT base FROM finance_settings").fetchone()[0] is not None:
            return
        values = [cents(v) for v in costs]
        if len(values)!=3 or any(v<0 or v>100000000 for v in values) or not values[0]:
            return
        if db.execute("""UPDATE finance_settings SET base=?,sleeve=?,label=?,revision=revision+1
                         WHERE base IS NULL""", values).rowcount:
            snapshot(db)


def permitted(request, db):
    if "web_guest" not in request:
        import shop
        return config.ADMIN_ID > 0 and shop.identity(request)["id"] == config.ADMIN_ID
    key = request.get("finance_key")
    if not key:
        return False
    owner = db.execute("SELECT owner_key FROM finance_settings").fetchone()[0]
    return bool(owner and hmac.compare_digest(key, owner))


def check(ok):
    if not ok:
        raise web.HTTPBadRequest(text="Проверьте суммы, ставку и даты.")


def money(data, field):
    value = data.get(field)
    check(type(value) is int and 0 <= value <= 1000000000)
    return value


def day(value):
    try:
        check(isinstance(value, str) and len(value)==10)
        parsed = date.fromisoformat(value)
        check(parsed.isoformat()==value and date(2000,1,1)<=parsed<=datetime.now(MSK).date())
        return value
    except ValueError:
        raise web.HTTPBadRequest(text="Проверьте дату.")


def change(db, data, telegram):
    op = data.get("op")
    if op in ("add","remove"):
        token = data.get("token")
        check(isinstance(token,str) and re.fullmatch("[a-f0-9]{32}",token))
        if op=="remove":
            db.execute("DELETE FROM finance_expenses WHERE token=?", (token,))
        else:
            amount = money(data,"amount")
            check(amount>0 and data.get("category") in CATEGORIES)
            db.execute("INSERT OR IGNORE INTO finance_expenses VALUES(?,?,?,?)",
                       (token, day(data.get("day")), data["category"], amount))
        return
    revision = data.get("revision")
    check(type(revision) is int and 0<=revision<2**31)
    if op=="access":
        if not telegram:
            raise web.HTTPForbidden(text="Только из Telegram.")
        import website
        address = data.get("email")
        key = None
        if address != "":
            secret = os.environ.get("KROOG_WEB_SECRET","").encode()
            check(len(secret)>=32)
            key = verification.digest(secret,"email:"+website.contact({"contact":address}).lower())
        updated = db.execute("UPDATE finance_settings SET owner_key=?,revision=revision+1 WHERE revision=?",
                             (key,revision))
    elif op=="costs":
        costs = [money(data,k) for k in ("base","sleeve","label")]
        check(costs[0]>0)
        updated = db.execute("UPDATE finance_settings SET base=?,sleeve=?,label=?,revision=revision+1 WHERE revision=?",
                             (*costs,revision))
        snapshot(db)
    elif op=="order":
        ref = data.get("ref")
        check(type(ref) is int and 0<ref<2**63)
        row = db.execute("SELECT details,paid_at FROM live_orders WHERE id=? AND paid_at IS NOT NULL",(ref,)).fetchone()
        check(row is not None)
        rate = data.get("rate")
        check(type(rate) is int and rate in (4,6))
        actual = None if data.get("actual") is None else money(data,"actual")
        shipping,freight,fee,refund = [money(data,k) for k in ("shipping","freight","fee","refund")]
        details = json.loads(row["details"])
        if delivery_fee(details):
            check(shipping==delivery_fee(details))
        check(refund <= cents(details["total"])-delivery_fee(details)+shipping)
        returned = day(data.get("returned")) if refund else None
        check(not returned or returned>=local(row["paid_at"]))
        db.execute("INSERT OR IGNORE INTO finance_orders(ref) VALUES(?)",(ref,))
        updated = db.execute("""UPDATE finance_orders SET actual=?,rate=?,shipping=?,freight=?,fee=?,
                 refund=?,returned=?,revision=revision+1 WHERE ref=? AND revision=?""",
                 (actual,rate,shipping,freight,fee,refund,returned,ref,revision))
    else:
        raise web.HTTPBadRequest(text="Неизвестная операция.")
    if not updated.rowcount:
        raise web.HTTPConflict(text="Данные изменились. Обновите отчёт.")


def local(stamp):
    return datetime.fromtimestamp(stamp,MSK).date().isoformat()


def totals():
    return dict.fromkeys(("count","qty","sales","discount","shipping","refund","net","cost",
                          "freight","fee","overhead","tax","profit","missing"),0)


def report(db, period):
    today = datetime.now(MSK).date().isoformat()
    period = period or today[:7]
    try:
        check(len(period) in (4,7,10))
        date.fromisoformat(period+"-01-01"[len(period)-4:])
        check(re.fullmatch(r"[0-9]{4}(-[0-9]{2}){0,2}",period))
    except ValueError:
        raise web.HTTPBadRequest(text="Проверьте период.")
    year = period[:4]
    groups, rows, annual = {}, [], 0
    size = 7 if len(period)==4 else 10
    def bucket(d):
        return groups.setdefault(d[:size],totals())
    for item in db.execute("""SELECT o.id,o.completed_no,o.paid_at,o.details,o.quantity,o.cancelled,f.*,
                           CASE WHEN y.sberpay=1 THEN 'SberPay · ЮKassa' WHEN y.ref IS NOT NULL THEN 'ЮKassa' WHEN rk.ref IS NOT NULL THEN 'Робокасса'
                           WHEN fr.sber THEN 'Сбер' ELSE '' END AS payment_provider,
                           y.payment_id AS yk_payment_id, fr.state AS receipt_state
                           FROM live_orders o LEFT JOIN finance_orders f ON f.ref=o.id
                           LEFT JOIN yk_invoice y ON y.ref=o.id AND y.state='paid'
                           LEFT JOIN rk_invoice rk ON rk.ref=o.id AND rk.state='paid'
                           LEFT JOIN fiscal_receipts fr ON fr.ref=o.id
                           WHERE o.paid_at IS NOT NULL ORDER BY o.paid_at DESC,o.id DESC"""):
        paid = local(item["paid_at"])
        returned = item["returned"] or ""
        if not (paid.startswith(year) or returned.startswith(year)):
            continue
        d = json.loads(item["details"])
        sale = cents(d["total"])-delivery_fee(d)
        discount = cents(d.get("discount_rub") or 0)
        rate = item["rate"] or 4
        shipping,freight,fee,refund = [item[k] or 0 for k in ("shipping","freight","fee","refund")]
        gross = sale + shipping
        cost = item["estimate"] if item["actual"] is None else item["actual"]
        tax = (gross*rate+50)//100
        correction = tax-((gross-refund)*rate+50)//100
        if paid.startswith(year):
            annual += gross-refund
        included, reversed_here = paid.startswith(period), returned.startswith(period)
        if not (included or reversed_here):
            continue
        if included:
            b = bucket(paid)
            for k,v in dict(count=1,qty=item["quantity"],sales=sale,discount=discount,shipping=shipping,
                            cost=cost or 0,missing=int(cost is None),freight=freight,fee=fee,tax=tax).items():
                b[k] += v
        if reversed_here:
            b = bucket(returned)
            b["refund"] += refund
            b["tax"] -= correction
        rows.append(dict(provider=item["payment_provider"],payment_id=item["yk_payment_id"],
                         receipt_state=item["receipt_state"],ref=item["id"],number=numbering.label(item),qty=item["quantity"],paid=paid,
                         cancelled=bool(item["cancelled"]),rate=rate,sale=sale,discount=discount,
                         actual=item["actual"],estimate=item["estimate"],cost=cost,shipping=shipping,
                         fee=fee,freight=freight,refund=refund,returned=returned,revision=item["revision"] or 0,
                         profit=None if cost is None else gross-refund-cost-fee-freight-tax+correction))
    expenses = [dict(r) for r in db.execute("SELECT * FROM finance_expenses WHERE day LIKE ? ORDER BY day DESC",
                                           (period+"%",))]
    for e in expenses:
        bucket(e["day"])["overhead"] += e["amount"]
    total = totals()
    for b in groups.values():
        b["net"] = b["sales"]+b["shipping"]-b["refund"]
        b["profit"] = b["net"]-sum(b[k] for k in ("cost","freight","fee","tax","overhead"))
        for k,v in b.items():
            total[k] += v
        if b["missing"]:
            b["profit"] = None
    if total["missing"]:
        total["profit"] = None
    cfg = db.execute("SELECT base,sleeve,label,revision,owner_key IS NOT NULL AS enabled FROM finance_settings").fetchone()
    return dict(period=period,today=today,total=total,annual=annual,limit=LIMIT,groups=groups,
                orders=rows,expenses=expenses,categories=CATEGORIES,settings=dict(cfg))


async def endpoint(request):
    import shop
    data = await shop.payload(request) if request.method=="POST" else None
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE" if data is not None else "BEGIN")
        if not permitted(request,db):
            raise web.HTTPForbidden(text="Нет доступа к финансам.")
        if data is not None:
            change(db,data,"web_guest" not in request)
        return web.json_response(report(db, request.query.get("period","")))
