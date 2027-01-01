"""Robokassa hosted checkout. Offline unless explicitly configured on the VPS."""
import asyncio
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import hmac
import json
import os
import re
import secrets
import time
from urllib.parse import quote

from aiohttp import web
import config
import database
import finance
import profiles
import receipts
import numbering

BASE = "https://kroogvinyl.ru/robokassa/"
HEADERS = {"Cache-Control":"private, no-store","Referrer-Policy":"no-referrer",
           "X-Robots-Tag":"noindex, nofollow","X-Content-Type-Options":"nosniff"}


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS rk_invoice(
        id INTEGER PRIMARY KEY, ref INTEGER UNIQUE, amount INTEGER NOT NULL,
        token TEXT UNIQUE NOT NULL, deadline INTEGER NOT NULL, state TEXT DEFAULT 'open',
        received INTEGER, notified INTEGER DEFAULT 0, attempt INTEGER DEFAULT 0,
        alerted INTEGER DEFAULT 0, alert_attempt INTEGER DEFAULT 0)""")
    if "retired_ref" not in {r[1] for r in db.execute("PRAGMA table_info(rk_invoice)")}:
        db.execute("ALTER TABLE rk_invoice ADD COLUMN retired_ref INTEGER")
    db.execute("CREATE INDEX IF NOT EXISTS rk_retired ON rk_invoice(retired_ref,state)")


def settings():
    """Local readiness only. A test payment cannot establish merchant activation."""
    kind = os.getenv("KROOG_RK_MODE")
    if kind not in ("test","live"):
        return "off","Приём платежей через Робокассу выключен на сервере."
    if kind=="live" and os.getenv("KROOG_RK_SMZ")!="enabled":
        return "off","На сервере не подтверждено подключение «Робочеков СМЗ»."
    first,second = credentials(kind)
    if not first or not second or first==second:
        return "off","Проверьте настройки паролей Робокассы на сервере."
    if kind=="test":
        return "test","Робокасса работает в тестовом режиме. Приём реальных платежей выключен."
    return "live","На сервере включён приём платежей через Робокассу."


def mode():
    return settings()[0]


def unavailable(row,details,inv):
    """Apply the same checks to both the manager's button and invoice creation."""
    if row["cancelled"] or row["paid_at"] is not None or row["completed_at"] or row["personal_erased_at"]:
        return "Заказ уже закрыт."
    if inv and inv["state"]=="review":
        return "Проверьте платёж в Робокассе перед любыми действиями."
    if not details.get("reserved",True):
        return "Онлайн-оплата возможна только для заказов с резервом."
    if not details.get("total"):
        return "Сумма к оплате равна нулю."
    kind,note = settings()
    if kind!="live":
        return note
    if inv and not renewable(row,inv):
        return None if current(row,inv) and link(inv) else "Счёт закрыт или истёк."
    if not row["indefinite"] and (not row["expires_at"] or row["expires_at"]<=time.time()+120):
        return "Срок резерва истёк или заканчивается."
    return None


def credentials(kind):
    return tuple(os.getenv(f"KROOG_RK_{kind.upper()}_{i}","") for i in (1,2))


def sign(*fields):
    return sha256(":".join(fields).encode()).hexdigest()


def current(order,inv):
    return (order and not order["cancelled"] and order["paid_at"] is None
            and not order["completed_at"] and not order["personal_erased_at"]
            and (order["indefinite"] or (order["expires_at"] and order["expires_at"]>=inv["deadline"]))
            and finance.cents(json.loads(order["details"])["total"])==inv["amount"])


def link(inv):
    if (inv and inv["state"]=="open" and time.time()<inv["deadline"]
            and mode()==("live" if inv["ref"] else "test")):
        return BASE+"pay#"+inv["token"]
    return None


def invoice(db,ref):
    return db.execute("""SELECT * FROM rk_invoice WHERE ref=? OR (retired_ref=? AND state='review')
                         ORDER BY state='review' DESC LIMIT 1""",(ref,ref)).fetchone()


def renewable(order,inv):
    return (inv and inv["state"]=="open" and inv["deadline"]<=time.time()
            and (order["indefinite"] or (order["expires_at"] or 0)>time.time()+120))


def insert(db,ref,amount,deadline):
    number=secrets.randbelow(1900000000)+10000000
    db.execute("INSERT INTO rk_invoice(id,ref,amount,token,deadline) VALUES(?,?,?,?,?)",
               (number,ref,amount,secrets.token_urlsafe(32),deadline))
    return db.execute("SELECT * FROM rk_invoice WHERE id=?",(number,)).fetchone()


async def issue(request):
    import shop
    shop.admin(request)
    data=await shop.payload(request)
    test="id" not in request.match_info
    if mode()!=("test" if test else "live"):
        raise web.HTTPConflict(text="Этот режим оплаты выключен.")
    with closing(database.get_connection()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        if test:
            inv=insert(db,None,10000,int(time.time())+3600)
        else:
            import yookassa_pay as yk
            ref=int(request.match_info["id"])
            yk.guard(db,ref,include_paid=True)
            if yk.selected(db)!="rk" or data.get("provider","rk")!="rk":
                raise web.HTTPConflict(text="Способ оплаты изменился. Обнови заказ.")
            o=db.execute("SELECT * FROM live_orders WHERE id=?",(ref,)).fetchone()
            if not o:
                raise web.HTTPNotFound(text="Заказ не найден.")
            d=json.loads(o["details"])
            inv=invoice(db,ref)
            reason=unavailable(o,d,inv)
            if reason:
                raise web.HTTPConflict(text=reason)
            amount=finance.cents(d["total"])
            if not amount or data.get("total")!=d["total"]:
                raise web.HTTPConflict(text="Обновите сумму заказа.")
            if renewable(o,inv):
                # Preserve old invoice identities for late signed callbacks.
                db.execute("UPDATE rk_invoice SET retired_ref=ref,ref=NULL,state='retired' WHERE id=?",(inv["id"],))
                inv=None
            expires=int(time.time())+86400 if o["indefinite"] else o["expires_at"]
            inv=inv or insert(db,ref,amount,int(expires)//60*60)
            if not current(o,inv) or not link(inv):
                raise web.HTTPConflict(text="Этот заказ нельзя оплатить.")
        return web.json_response({"url":link(inv)})


def params(inv, shipping=0, carrier=None, number=None):
    test=inv["ref"] is None
    amount=f'{Decimal(inv["amount"])/100:.2f}'
    title="Тестовый платёж" if test else receipts.name(number or inv["ref"])
    items=[{"name":title,"quantity":1,"sum":(inv["amount"]-shipping)/100,"tax":"none"}]
    if shipping:
        items.append({"name":"Доставка СДЭК" if carrier=="cdek" else "Доставка Почтой России" if carrier=="postal" else "Доставка Ozon с учётом страхования","quantity":1,"sum":shipping/100,"tax":"none"})
    receipt=quote(json.dumps({"items":items},ensure_ascii=False,separators=(",",":")),safe="")
    num=str(inv["id"])
    pw=credentials("test" if test else "live")[0]
    result=dict(MerchantLogin="kroogvinyl",InvId=num,OutSum=amount,Receipt=receipt,
                Description=title,Culture="ru",Encoding="utf-8",
                ExpirationDate=datetime.fromtimestamp(inv["deadline"],finance.MSK).strftime("%Y-%m-%dT%H:%M"),
                SignatureValue=sign("kroogvinyl",amount,num,receipt,pw))
    if test:
        result["IsTest"]="1"
    return result


async def start(request):
    if request.content_length is None or request.content_length>128:
        raise web.HTTPBadRequest()
    token=await request.read()
    if not re.fullmatch(rb"[a-zA-Z0-9_-]{43}",token):
        raise web.HTTPBadRequest()
    with closing(database.get_connection()) as db:
        inv=db.execute("SELECT * FROM rk_invoice WHERE token=?",(token.decode(),)).fetchone()
        if not link(inv):
            raise web.HTTPGone(text="Счёт закрыт или недоступен.")
        o=None
        if inv["ref"]:
            o=db.execute("SELECT * FROM live_orders WHERE id=?",(inv["ref"],)).fetchone()
            if not current(o,inv) or invoice(db,inv["ref"])["id"]!=inv["id"]:
                raise web.HTTPGone(text="Заказ уже закрыт.")
        details=json.loads(o["details"]) if o else {}
        shipping=finance.delivery_fee(details)
        return web.json_response(dict(fields=params(inv,shipping,details.get("carrier"),numbering.code(o["id"]) if o else None),
                                      shipping=shipping,number=numbering.code(o["id"]) if o else None),headers=HEADERS)


async def result(request):
    import shop
    if (request.content_type!="application/x-www-form-urlencoded" or
            request.content_length is None or request.content_length>16384):
        raise web.HTTPBadRequest()
    form=await request.post()
    if any(k.lower().startswith("shp_") or len(form.getall(k))!=1 for k in form):
        raise web.HTTPBadRequest()
    num,raw,sig=[form.get(k,"") for k in ("InvId","OutSum","SignatureValue")]
    if not (re.fullmatch(r"[1-9][0-9]{0,9}",num) and re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,6})?",raw)
            and re.fullmatch(r"[0-9a-fA-F]{64}",sig)):
        raise web.HTTPBadRequest()
    with closing(database.get_connection()) as db,db:
        inv=db.execute("SELECT * FROM rk_invoice WHERE id=?",(num,)).fetchone()
        kind="live" if inv and (inv["ref"] or inv["retired_ref"]) else "test"
        key=credentials(kind)[1]
        if (not key or not inv or not hmac.compare_digest(sig.lower(),sign(raw,num,key))
                or Decimal(raw)*100!=inv["amount"] or (kind=="live" and form.get("IsTest")=="1")):
            raise web.HTTPForbidden()
        db.execute("BEGIN IMMEDIATE")
        inv=db.execute("SELECT * FROM rk_invoice WHERE id=?",(num,)).fetchone()
        if inv["state"]=="retired":
            db.execute("UPDATE rk_invoice SET state='review',received=? WHERE id=?",(int(time.time()),num))
        elif inv["state"]=="open":
            now=int(time.time())
            state="test"
            if inv["ref"]:
                shop.expire_orders(db)
                order=db.execute("SELECT * FROM live_orders WHERE id=?",(inv["ref"],)).fetchone()
                import yookassa_pay as yk
                if not yk.invoice(db,inv["ref"]) and current(order,inv) and invoice(db,inv["ref"])["id"]==inv["id"] and now<=inv["deadline"] and mode()=="live":
                    shop.apply_payment(db,order)
                    receipts.enqueue(db,order,"rk")
                    state="paid"
                else:
                    state="review"
            db.execute("UPDATE rk_invoice SET state=?,received=? WHERE id=?",(state,now,num))
    return web.Response(text="OK"+num,headers=HEADERS)


async def page(request):
    return web.FileResponse(__import__("shop").APP/"payment.html",headers=HEADERS)


async def notify(bot):
    import verification
    now=int(time.time())
    with closing(database.get_connection()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        issue=db.execute("""SELECT * FROM rk_invoice WHERE state IN ('review','paid') AND alerted=0
                            AND alert_attempt<? LIMIT 1""",(now-300,)).fetchone()
        if issue:
            db.execute("UPDATE rk_invoice SET alert_attempt=? WHERE id=?",(now,issue["id"]))
        inv=db.execute("""SELECT * FROM rk_invoice WHERE state='open' AND ref IS NOT NULL
                     AND deadline>? AND notified=0 AND attempt<? ORDER BY attempt LIMIT 1""",(now,now-180)).fetchone()
        if inv:
            db.execute("UPDATE rk_invoice SET attempt=? WHERE id=?",(now,inv["id"]))
            o=db.execute("SELECT * FROM live_orders WHERE id=?",(inv["ref"],)).fetchone()
            if not current(o,inv) or invoice(db,inv["ref"])["id"]!=inv["id"] or (o["user_id"]>0 and not profiles.enabled(db,o["user_id"])):
                db.execute("UPDATE rk_invoice SET notified=-1 WHERE id=?",(inv["id"],))
                inv=None
    if issue:
        status="Оплата учтена" if issue["state"]=="paid" else "Проверьте платёж вручную. Заказ не изменён"
        with closing(database.get_connection()) as db:
            order=db.execute("SELECT id,completed_no FROM live_orders WHERE id=?",(issue["ref"] or issue["retired_ref"],)).fetchone()
        await bot.send_message(config.ADMIN_ID,f'{status}. Заказ {numbering.label(order) if order else "—"}. Robokassa №{issue["id"]}, {issue["amount"]/100:.2f} ₽.',parse_mode=None)
        with closing(database.get_connection()) as db,db:
            db.execute("UPDATE rk_invoice SET alerted=1 WHERE id=?",(issue["id"],))
    if inv and link(inv):
        body=f'Круг · заказ {numbering.code(o["id"])}. К оплате {inv["amount"]/100:.2f} ₽.\nОплатить через Робокассу\n'+link(inv)
        if o["user_id"]>0:
            await bot.send_message(o["user_id"],body,parse_mode=None,disable_web_page_preview=True)
        else:
            await asyncio.to_thread(verification.mail_message,json.loads(o["details"])["contact"],"Круг · Счёт на оплату",body)
        with closing(database.get_connection()) as db,db:
            db.execute("UPDATE rk_invoice SET notified=1 WHERE id=?",(inv["id"],))
