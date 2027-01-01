"""Owner-paired desktop. Only live, explicitly opted-in retail payments can be issued.
The device never gets a shop session, customer contacts or a payment credential.
"""
from contextlib import closing
import hashlib
import hmac
import json
import secrets
import time
import re
from aiohttp import web

import database
import npd_client
import receipts

ACTIVE = ("queued_browser","filling_browser","issuing_browser")
TTL = 45
PAIR_TTL = 600
KEY = re.compile(r"[A-Za-z0-9_-]{32,64}")


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS receipt_device (
        id INTEGER PRIMARY KEY CHECK(id=1), challenge TEXT, expires INTEGER, device TEXT,
        seen INTEGER DEFAULT 0, ready INTEGER DEFAULT 0, problem TEXT, warned INTEGER DEFAULT 0)""")
    db.execute("INSERT OR IGNORE INTO receipt_device(id) VALUES(1)")
    for table, fields in (
        ("checkout_settings", ("via_browser","has_sberpay")),
        ("yk_invoice", ("via_browser","sberpay")),
        ("fiscal_receipts", ("device_job",)),
    ):
        present={r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        for name in fields:
            if name not in present:
                declaration="TEXT" if name=="device_job" else "INTEGER NOT NULL DEFAULT 0"
                db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")


def digest(key):
    return hashlib.sha256(key.encode("ascii")).hexdigest()


def state(db):
    row=db.execute("SELECT * FROM receipt_device WHERE id=1").fetchone()
    now=int(time.time())
    online=bool(row["device"] and 0<=now-row["seen"]<TTL)
    return dict(paired=bool(row["device"]),online=online,ready=bool(online and row["ready"]),
                problem=row["problem"] if online else None)


def owner(db, op):
    if op=="pair_browser":
        if state(db)["paired"]:
            raise web.HTTPConflict(text="Сначала отключи прежнее устройство.")
        code=secrets.token_urlsafe(24)
        db.execute("UPDATE receipt_device SET challenge=?,expires=? WHERE id=1",
                   (digest(code),int(time.time())+PAIR_TTL))
        return {"pair":code}
    if op!="forget_browser":
        raise web.HTTPBadRequest()
    # Immediate revocation, including jobs reserved by a lost computer.
    db.execute("UPDATE receipt_device SET device=NULL,challenge=NULL,ready=0,seen=0,problem=NULL")
    db.execute("""UPDATE checkout_settings SET provider='off' WHERE via_browser=1 AND provider='yk'""")
    db.execute("""UPDATE fiscal_receipts SET state='review',device_job=NULL
                  WHERE state IN (?,?,?)""",ACTIVE)
    return {}


def maintenance(db, now):
    # Even if the machine disappears after submission, never release another sale.
    db.execute("""UPDATE fiscal_receipts SET state='review',device_job=NULL WHERE
        (state IN ('issuing_browser','filling_browser') AND due<=?) OR
        (state='queued_browser' AND paid<?)""",(now,now-75))


def eligible(db,job):
    if not job or job["sber"] or not job["yk_payment_id"] or job["receipt"]:
        return None
    if not db.execute("""SELECT 1 FROM yk_invoice y LEFT JOIN finance_orders f ON y.ref=f.ref
           WHERE y.ref=? AND y.payment_id=? AND y.via_browser=1 AND y.external_receipt=0
           AND y.state='paid' AND COALESCE(f.refund,0)=0""",
           (job["ref"],job["yk_payment_id"])).fetchone():
        return None
    return receipts.eligible(db,job)


def claim(db,now):
    if db.execute("SELECT 1 FROM fiscal_receipts WHERE state IN ('filling_browser','issuing_browser')").fetchone():
        return None
    job=db.execute("""SELECT * FROM fiscal_receipts WHERE state='queued_browser'
                   ORDER BY paid,ref LIMIT 1""").fetchone()
    if not job:
        return None
    row=eligible(db,job)
    if not row or not -20<=now-job["paid"]<=75:
        db.execute("UPDATE fiscal_receipts SET state='review' WHERE ref=?",(job["ref"],))
        return None
    try:
        payload=receipts.sale(job,json.loads(row["details"]))
    except (ValueError,TypeError):
        db.execute("UPDATE fiscal_receipts SET state='review' WHERE ref=?",(job["ref"],))
        return None
    nonce=secrets.token_urlsafe(24)
    db.execute("""UPDATE fiscal_receipts SET state='filling_browser',due=?,device_job=?
                WHERE ref=?""",(now+55,digest(nonce),job["ref"]))
    return dict(job=nonce, paid=job["paid"], total=payload["totalAmount"],
                items=payload["services"], seller=npd_client.SELLER)


def process(db,data,key):
    now=int(time.time())
    row=db.execute("SELECT * FROM receipt_device WHERE id=1").fetchone()
    op=data.get("op")
    if not KEY.fullmatch(key):
        raise web.HTTPForbidden()
    if op=="pair":
        if (row["device"] or not row["challenge"] or row["expires"]<=now
                or not hmac.compare_digest(row["challenge"],digest(key))):
            raise web.HTTPForbidden()
        device=secrets.token_urlsafe(32)
        db.execute("""UPDATE receipt_device SET device=?, challenge=NULL, expires=NULL,
                   ready=0,seen=0,warned=0,problem=NULL""",(digest(device),))
        return {"device":device,"seller":npd_client.SELLER}
    if not row["device"] or not hmac.compare_digest(row["device"],digest(key)):
        raise web.HTTPForbidden()
    if op=="poll":
        code=data.get("state")
        if code not in ("login","seller","form","ok","offline","check"):
            raise web.HTTPBadRequest()
        if code=="ok" and data.get("seller")!=npd_client.SELLER:
            code="seller"
        db.execute("""UPDATE receipt_device SET ready=?,seen=?,problem=?,
                   warned=CASE WHEN ? THEN 0 ELSE warned END""",
                   (int(code=="ok"),now,code,int(code=="ok")))
        maintenance(db,now)
        return {"sale":claim(db,now) if code=="ok" else None}
    nonce=data.get("job")
    if not isinstance(nonce,str) or not KEY.fullmatch(nonce):
        raise web.HTTPBadRequest()
    job=db.execute("SELECT * FROM fiscal_receipts WHERE device_job=?",(digest(nonce),)).fetchone()
    if not job or job["due"]<=now or job["state"] not in ACTIVE[1:]:
        raise web.HTTPConflict()
    ref=job["ref"]
    if op=="stop":
        db.execute("UPDATE fiscal_receipts SET state='review',device_job=NULL WHERE ref=?",(ref,))
        db.execute("UPDATE receipt_device SET ready=0,problem='check'")
        return {"ok":True}
    if not eligible(db,job):
        raise web.HTTPConflict()
    if op=="authorize" and job["state"]=="filling_browser":
        if (data.get("seller")!=npd_client.SELLER or type(data.get("cents")) is not int or data.get("cents")!=job["amount"]
                or data.get("title")!=job["title"] or now-job["paid"]>120):
            raise web.HTTPConflict()
        db.execute("UPDATE fiscal_receipts SET state='issuing_browser',due=? WHERE ref=?",(now+90,ref))
        return {"authorized":True}
    if op=="done" and job["state"]=="issuing_browser":
        rid=data.get("receipt")
        if (not isinstance(rid,str) or not receipts.RID.fullmatch(rid)
                or db.execute("SELECT 1 FROM fiscal_receipts WHERE lower(receipt)=lower(?)",(rid,)).fetchone()):
            raise web.HTTPConflict()
        db.execute("""UPDATE fiscal_receipts SET state='deliver',device_job=NULL,receipt=?,due=0,
                   attempts=0 WHERE ref=?""",(rid,ref))
        return {"ok":True}
    raise web.HTTPConflict()


async def device(request):
    # Separate, strictly scoped machine endpoint. Browser cookies grant no rights.
    if (request.method!="POST" or request.content_type!="application/json" or
            request.headers.get("Origin") or request.headers.get("Content-Encoding")
            or request.content_length is None or request.content_length>2048):
        raise web.HTTPBadRequest()
    auth=request.headers.get("Authorization","")
    if not auth.startswith("Bearer ") or not KEY.fullmatch(auth[7:]):
        raise web.HTTPForbidden()
    try:
        data=await request.json()
    except (ValueError,UnicodeError,RecursionError):
        raise web.HTTPBadRequest() from None
    if not isinstance(data,dict):
        raise web.HTTPBadRequest()
    with closing(database.get_connection()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        result=process(db,data,auth[7:])
    return web.json_response(result,headers={"Cache-Control":"private, no-store",
                                             "X-Content-Type-Options":"nosniff"})
