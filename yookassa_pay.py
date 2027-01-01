"""Hosted one-stage YooKassa payments for confirmed retail orders.

The browser never decides whether a payment succeeded. The bot reconciles
outstanding attempts with the merchant API, including after a restart.
"""
import asyncio
import base64
from contextlib import closing, suppress
from datetime import datetime
import hmac
import json
import logging
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import urlsplit
import uuid

import aiohttp
from aiohttp import web
from cryptography.fernet import Fernet, InvalidToken

import config
import database
import finance
import npd_client as npd
import numbering
import profiles
import receipts
import receipt_device as device
import robopay
import verification

PENDING = ("creating", "pending")
RETURN = "https://kroogvinyl.ru/#payment"
PAYMENT_ID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
LOCK = asyncio.Lock()


class Problem(Exception):
    """Fixed public messages only. Do not echo remote payloads or credentials."""


class Rejected(Problem):
    """Definitive rejection of a create request."""


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS checkout_settings(
        id INTEGER PRIMARY KEY CHECK(id=1), provider TEXT CHECK(provider IN ('yk','rk','off')),
        revision INTEGER NOT NULL DEFAULT 0)""")
    db.execute("INSERT OR IGNORE INTO checkout_settings(id) VALUES(1)")
    db.execute("""CREATE TABLE IF NOT EXISTS yk_invoice(
        attempt TEXT PRIMARY KEY, ref INTEGER NOT NULL, merchant TEXT NOT NULL,
        amount INTEGER NOT NULL CHECK(amount>0), created INTEGER NOT NULL,
        state TEXT NOT NULL, payment_id TEXT UNIQUE, url TEXT, fee INTEGER,
        due INTEGER DEFAULT 0, failures INTEGER DEFAULT 0, problem TEXT,
        notified INTEGER DEFAULT 0, send_due INTEGER DEFAULT 0,
        alerted INTEGER DEFAULT 0, alert_due INTEGER DEFAULT 0,
        receipt_alert TEXT DEFAULT '', receipt_due INTEGER DEFAULT 0)""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS yk_one_order ON yk_invoice(ref)
                  WHERE state NOT IN ('canceled','rejected')""")
    db.execute("CREATE INDEX IF NOT EXISTS yk_poll ON yk_invoice(state,due)")
    for table in ("checkout_settings","yk_invoice"):
        if "external_receipt" not in {r[1] for r in db.execute(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN external_receipt INTEGER NOT NULL DEFAULT 0")


def path():
    return Path(database.DB_PATH).resolve().with_name(".kroog-yookassa.enc")


def vault():
    secret = os.environ.get("KROOG_WEB_SECRET","").encode()
    if len(secret)<32:
        raise Problem("На сервере не настроено защищённое хранение ключа.")
    return Fernet(base64.urlsafe_b64encode(hmac.digest(secret,b"kroog/yookassa/v1","sha256")))


def credentials():
    try:
        merchant, key = json.loads(vault().decrypt(path().read_bytes()))
        validate(merchant,key)
        return merchant,key
    except (OSError, InvalidToken, ValueError, TypeError):
        raise Problem("Подключи рабочий магазин ЮKassa в настройках оплаты.") from None


def validate(merchant,key):
    if (not isinstance(merchant,str) or not re.fullmatch(r"[1-9][0-9]{0,17}",merchant)
            or not isinstance(key,str) or not re.fullmatch(r"live_[!-~]{12,240}",key)):
        raise Problem("Нужны ShopID и рабочий ключ live_ из одного магазина ЮKassa.")


def store(merchant,key):
    target=path()
    encrypted=vault().encrypt(json.dumps([merchant,key]).encode())
    with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as f:
        try:
            f.write(encrypted)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name,target)
        finally:
            Path(f.name).unlink(missing_ok=True)


async def api(auth, endpoint, body=None, attempt=None):
    if not (endpoint=="me" or endpoint=="payments" or
            (endpoint.startswith("payments/") and PAYMENT_ID.fullmatch(endpoint[9:]))):
        raise Problem("Некорректный номер платежа.")
    headers = {"Accept":"application/json"}
    if body is not None:
        headers["Idempotence-Key"]="kroog-"+attempt
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10),
                                         auth=aiohttp.BasicAuth(*auth),trust_env=False) as session:
            async with session.request("POST" if body else "GET",
                    "https://api.yookassa.ru/v3/"+endpoint,headers=headers,
                    json=body,allow_redirects=False) as response:
                if response.status in (400,401,403,404,405,415,422):
                    raise Rejected("ЮKassa отклонила запрос. Проверь магазин, ключ и параметры оплаты.")
                if response.status!=200:
                    raise Problem("Нет подтверждения от ЮKassa. Повторим сверку автоматически.")
                obj=await response.json()
                if not isinstance(obj,dict):
                    raise ValueError
                return obj
    except (aiohttp.ClientError,OSError,asyncio.TimeoutError,ValueError):
        raise Problem("Нет ответа ЮKassa. Статус оплаты пока неизвестен.") from None


async def check_store(auth):
    validate(*auth)
    r=await api(auth,"me")
    if (str(r.get("account_id"))!=auth[0] or r.get("test") is not False
            or r.get("status")!="enabled" or not r.get("payment_methods")):
        raise Problem("Нужен активный рабочий магазин ЮKassa с доступными способами оплаты.")
    # fiscalization_enabled is a deprecated, optional compatibility field.
    if r.get("fiscalization_enabled",False) is not False or "fiscalization" in r:
        raise Problem("В ЮKassa включена фискализация. Перед подключением проверь, кто формирует чек.")
    return "sberbank" in r["payment_methods"]


async def check_npd():
    if not npd.path().is_file():
        raise Problem("Подключи «Мой налог» для автоматической выдачи чека.")
    async with npd.LOCK:
        try:
            r=await npd.call("v1/user",token=await npd.access())
            if str(r.get("inn"))!=npd.SELLER or r.get("restrictedMode"):
                raise npd.Reconnect()
        except (npd.Unavailable, OSError, KeyError, TypeError):
            raise Problem("Проверь вход в «Мой налог» для авточеков мастерской.") from None


def browser(db):
    return bool(db.execute("SELECT via_browser FROM checkout_settings WHERE id=1").fetchone()[0])


def selected(db):
    setting=db.execute("SELECT provider FROM checkout_settings WHERE id=1").fetchone()[0]
    return setting or ("rk" if robopay.mode()=="live" else "off")


def external(db):
    return bool(db.execute("SELECT external_receipt FROM checkout_settings WHERE id=1").fetchone()[0])


def ready(db):
    kind=selected(db)
    if kind=="rk":
        return robopay.mode()=="live"
    return kind=="yk" and path().is_file() and (
        device.state(db)["ready"] if browser(db) else external(db) or npd.path().is_file())


def status(db):
    try:
        mid=credentials()[0]
    except Problem:
        mid=None
    revision=db.execute("SELECT revision FROM checkout_settings WHERE id=1").fetchone()[0]
    issues=db.execute("""SELECT ref,problem FROM yk_invoice WHERE state='review'
        OR (state IN ('creating','pending') AND failures>=3)
        OR (state='paid' AND fee IS NULL) ORDER BY created DESC LIMIT 20""")
    return dict(provider=selected(db),revision=revision,merchant=mid,npd=npd.path().is_file(),external=external(db),
                browser=browser(db),device=device.state(db),
                rk=robopay.mode()=="live",ready=ready(db),issues=[
                    dict(ref=r[0],number=numbering.code(r[0]),problem=r[1]) for r in issues])


async def configure(request):
    import shop
    shop.admin(request)
    data=await shop.payload(request)
    op=data.get("op")
    if op=="status":
        with closing(database.get_connection()) as db:
            return web.json_response(status(db))
    if op not in ("connect","select","pair_browser","forget_browser") or type(data.get("revision")) is not int:
        raise web.HTTPBadRequest()
    shop.limit_requests(config.ADMIN_ID,"checkout-settings",12)
    kind=data.get("provider")
    async with LOCK:
        try:
            if op in ("pair_browser","forget_browser"):
                with closing(database.get_connection()) as db,db:
                    db.execute("BEGIN IMMEDIATE")
                    if data["revision"]!=status(db)["revision"]:
                        raise Problem("Обнови настройки.")
                    extra=device.owner(db,op)
                    db.execute("UPDATE checkout_settings SET revision=revision+1")
                    return web.json_response(status(db)|extra,headers={"Cache-Control":"private, no-store"})
            if op=="connect":
                auth=(data.get("merchant"),data.get("key"))
                has_sber=await check_store(auth)
            elif kind=="yk":
                manual=data.get("external_receipt") is True
                via=data.get("browser_receipt") is True
                if (manual and via) or data.get("auto_receipt") is not (not manual):
                    raise Problem("Подтверди один способ выдачи чека для физлица.")
                has_sber=await check_store(credentials())
                if not (manual or via):
                    await check_npd()
            elif kind=="rk":
                if robopay.mode()!="live":
                    raise Problem(robopay.settings()[1])
            elif kind!="off":
                raise web.HTTPBadRequest()
            with closing(database.get_connection()) as db,db:
                db.execute("BEGIN IMMEDIATE")
                s=status(db)
                if data.get("revision")!=s["revision"]:
                    raise Problem("Настройки изменились. Обнови их и повтори.")
                if op=="connect":
                    if (db.execute("""SELECT 1 FROM yk_invoice WHERE merchant<>?
                                  AND state IN ('creating','pending','review')""",(auth[0],)).fetchone()
                            or (s["provider"]=="yk" and s["merchant"]!=auth[0])):
                        raise Problem("Нельзя менять магазин при активных счетах или включённой ЮKassa.")
                    store(*auth)
                    kind=s["provider"]
                elif kind=="yk":
                    if via and not device.state(db)["ready"]:
                        raise Problem("Открой программу «КРУГ · Авточеки» и войди в «Мой налог».")
                    db.execute("UPDATE checkout_settings SET external_receipt=?,via_browser=? WHERE id=1",
                               (int(manual),int(via)))
                if op=="connect" or kind=="yk":
                    db.execute("UPDATE checkout_settings SET has_sberpay=?",(int(has_sber),))
                db.execute("UPDATE checkout_settings SET provider=?,revision=revision+1 WHERE id=1",(kind,))
                return web.json_response(status(db))
        except Problem as e:
            raise web.HTTPConflict(text=str(e)) from None
        except OSError:
            raise web.HTTPConflict(text="Не удалось сохранить подключение.") from None


def invoice(db,ref):
    return db.execute("""SELECT * FROM yk_invoice WHERE ref=?
                      AND state NOT IN ('canceled','rejected')""",(ref,)).fetchone()


def guard(db,ref,*,include_paid=False):
    inv=invoice(db,ref)
    if inv and (include_paid or inv["state"]!="paid"):
        raise web.HTTPConflict(text="У заказа есть платёж ЮKassa. Дождись сверки оплаты в карточке.")


def valid_url(url):
    if not isinstance(url,str) or not re.fullmatch(r"[!-~]{1,2048}",url) or "\\" in url:
        return False
    try:
        u=urlsplit(url)
        return u.scheme=="https" and u.netloc in ("yoomoney.ru","yookassa.ru") and u.path.startswith("/")
    except ValueError:
        return False


def link(inv):
    if inv and inv["state"]=="pending" and inv["failures"]<3 and valid_url(inv["url"]):
        return inv["url"]


def blocked(row,details,manual,via=False,online=False):
    if row["cancelled"] or row["paid_at"] is not None or row["completed_at"] or row["personal_erased_at"]:
        return "Заказ уже закрыт."
    if not details.get("reserved",True) or not details.get("total"):
        return "Для оплаты нужен резерв и положительная сумма."
    if not row["indefinite"] and (row["expires_at"] or 0)<=time.time()+120:
        return "Срок резерва истёк или заканчивается."
    if via and not online:
        return "Для авточека нужна запущенная программа с открытым кабинетом ФНС."
    if not (manual or via) and not npd.path().is_file():
        return "Подключи «Мой налог» для автоматической выдачи чека."
    if not path().is_file():
        return "Подключи рабочий магазин ЮKassa."
    if not 0<=finance.delivery_fee(details)<finance.cents(details["total"]):
        return "Проверь стоимость доставки и заказа."
    if -(1<<61)<row["user_id"]<=0:
        return "Нет канала доставки чека."
    return None


def details_for(db,row,d,rk):
    """Older clients understand the invoice fields. Each order keeps its provider."""
    inv=invoice(db,row["id"])
    provider="yk" if inv else "rk" if rk else selected(db)
    if provider=="yk":
        manual=bool(inv["external_receipt"]) if inv else external(db)
        via=bool(inv["via_browser"]) if inv else browser(db)
        sber=bool(inv["sberpay"]) if inv else bool(db.execute("SELECT has_sberpay FROM checkout_settings").fetchone()[0])
        reason=blocked(row,d,manual,via,device.state(db)["ready"]) if not inv else {
            "creating":"Уточняем создание платежа в ЮKassa.",
            "review":"Нужна сверка платежа в ЮKassa.",
            "paid":"Заказ оплачен."}.get(inv["state"])
        return dict(provider="yk",external_receipt=manual,browser_receipt=via,sberpay=sber,rk_reason=reason,rk_enabled=True,rk_state=inv["state"] if inv else None,
                    rk_sent=inv["notified"] if inv else None,rk_number=(inv["payment_id"] or "") if inv else None,
                    rk_url=link(inv),yk_pending=bool(inv and inv["state"] in PENDING),
                    yk_problem=inv["problem"] if inv else None)
    reason=robopay.unavailable(row,d,rk)
    if provider=="off" and robopay.mode()=="live":
        reason="Онлайн-оплата выключена в настройках."
    if rk and selected(db)!="rk" and not robopay.link(rk):
        reason="У заказа уже был счёт Робокассы. Сначала сверь оплату."
    return dict(provider=provider,rk_reason=reason,rk_enabled=provider=="rk" and robopay.mode()=="live",
                rk_state=rk["state"] if rk else None,rk_sent=rk["notified"] if rk else None,
                rk_number=rk["id"] if rk else None,rk_url=robopay.link(rk) if not reason else None)


def amount_text(cents):
    return f"{cents//100}.{cents%100:02d}"


def payload(inv):
    body=dict(amount=dict(value=amount_text(inv["amount"]),currency="RUB"),capture=True,
                confirmation=dict(type="redirect",return_url=RETURN),
                description="КРУГ · заказ "+numbering.code(inv["ref"]),
                metadata=dict(kroog_order=str(inv["ref"]),kroog_attempt=inv["attempt"]))
    if inv["sberpay"]:
        body["payment_method_data"]={"type":"sberbank"}
    return body


def verified(inv,obj):
    """Match the complete intent. Only a GET may authorize the local sale."""
    meta=obj.get("metadata")
    return (obj.get("test") is False and isinstance(obj.get("id"),str)
            and PAYMENT_ID.fullmatch(obj["id"]) and (not inv["payment_id"] or inv["payment_id"]==obj["id"])
            and isinstance(obj.get("recipient"),dict)
            and str(obj["recipient"].get("account_id"))==inv["merchant"]
            and obj.get("amount")==payload(inv)["amount"] and isinstance(meta,dict)
            and meta.get("kroog_order")==str(inv["ref"]) and meta.get("kroog_attempt")==inv["attempt"])


def fee_from(obj,gross):
    net=obj.get("income_amount")
    if (isinstance(net,dict) and net.get("currency")=="RUB" and isinstance(net.get("value"),str)
            and re.fullmatch(r"[0-9]{1,12}\.[0-9]{2}",net["value"])):
        fee=gross-finance.cents(net["value"])
        if 0<=fee<=gross:
            return fee
    return None


def captured(obj):
    try:
        dt=datetime.fromisoformat(obj["captured_at"].replace("Z","+00:00"))
        if dt.tzinfo:
            return int(dt.timestamp())
    except (KeyError,AttributeError,TypeError,ValueError,OverflowError):
        pass
    return 0


def record(attempt,obj,*,is_get):
    """All local effects commit together, before messaging or registering income."""
    import shop
    now=int(time.time())
    with closing(database.get_connection()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        inv=db.execute("SELECT * FROM yk_invoice WHERE attempt=?",(attempt,)).fetchone()
        if not inv or inv["state"] not in PENDING:
            return
        def finish(state,problem=None,fee=None):
            db.execute("""UPDATE yk_invoice SET state=?,url=NULL,problem=?,fee=?,failures=0,
                          alerted=0,alert_due=0 WHERE attempt=?""",(state,problem,fee,attempt))
        if inv["state"]=="pending" and not is_get:
            return
        if not verified(inv,obj):
            finish("review","Данные платежа не совпали с заказом. Сверь в ЮKassa.")
            return
        pid=obj["id"]
        existing=db.execute("SELECT 1 FROM yk_invoice WHERE payment_id=? AND attempt<>?",(pid,attempt)).fetchone()
        if existing:
            finish("review","Номер платежа уже связан с другим заказом.")
            return
        db.execute("UPDATE yk_invoice SET payment_id=? WHERE attempt=?",(pid,attempt))
        status=obj.get("status")
        if not is_get or status=="pending":
            redirect=obj.get("confirmation") or {}
            url=redirect.get("confirmation_url") if isinstance(redirect,dict) and redirect.get("type")=="redirect" else None
            if status=="pending" and obj.get("paid") is False:
                # Keep checking the merchant API if no safe redirect was provided.
                url=url if valid_url(url) else inv["url"]
            else:
                url=None
            eta=now+(4 if now-inv["created"]<180 else 15) if status=="pending" else now
            db.execute("""UPDATE yk_invoice SET state='pending',url=?,due=?,failures=0,
                       problem=?,alerted=0 WHERE attempt=?""",(url,eta,
                       None if url else "Сверяем статус платежа в ЮKassa.",attempt))
            return
        if status=="canceled" and obj.get("paid") is False:
            finish("canceled")
            return
        paid=captured(obj)
        refund=obj.get("refunded_amount",{"value":"0.00","currency":"RUB"})
        order=db.execute("SELECT * FROM live_orders WHERE id=?",(inv["ref"],)).fetchone()
        if (status!="succeeded" or obj.get("paid") is not True or not paid
                or not inv["created"]-300<=paid<=now+300 or refund!={"value":"0.00","currency":"RUB"}
                or (inv["sberpay"] and (not isinstance(obj.get("payment_method"),dict) or
                                        obj["payment_method"].get("type")!="sberbank"))
                or not order or order["paid_at"] is not None or order["cancelled"]
                or order["completed_at"] or order["personal_erased_at"]
                or robopay.invoice(db,inv["ref"])
                or db.execute("SELECT 1 FROM fiscal_receipts WHERE ref=?",(inv["ref"],)).fetchone()):
            finish("review","Сверь платёж, возвраты и состояние заказа в ЮKassa.")
            return
        details=json.loads(order["details"])
        if not details.get("reserved",True) or finance.cents(details["total"])!=inv["amount"]:
            finish("review","Изменилась бронь или сумма заказа.")
            return
        fee=fee_from(obj,inv["amount"])
        shop.apply_payment(db,order,paid_at=paid)
        db.execute("INSERT OR IGNORE INTO finance_orders(ref) VALUES(?)",(inv["ref"],))
        if fee is not None:
            db.execute("UPDATE finance_orders SET fee=?,revision=revision+1 WHERE ref=?",(fee,inv["ref"]))
        finish("paid",None if fee is not None else "Проверь комиссию в отчёте ЮKassa.",fee)
        receipts.enqueue(db,order,"yk",payment_id=pid,external=bool(inv["external_receipt"]),browser=bool(inv["via_browser"]))


def failure(inv,message,final=False):
    now=int(time.time())
    with closing(database.get_connection()) as db,db:
        db.execute("""UPDATE yk_invoice SET problem=?,failures=failures+1,due=?,
            state=CASE WHEN ? THEN 'rejected' ELSE state END
            WHERE attempt=? AND state=? AND due=?""",
            (message,now+min(120,5*2**min(5,inv["failures"])),int(final),
             inv["attempt"],inv["state"],inv["due"]))


async def reconcile(inv):
    auth=credentials()
    if auth[0]!=inv["merchant"]:
        raise Problem("Восстанови подключение магазина, выставившего счёт.")
    if inv["payment_id"]:
        obj=await api(auth,"payments/"+inv["payment_id"])
        record(inv["attempt"],obj,is_get=True)
    else:
        # Never submit the same intent beyond YooKassa's 24-hour deduplication window.
        if time.time()-inv["created"]>=23*3600:
            with closing(database.get_connection()) as db,db:
                db.execute("""UPDATE yk_invoice SET state='review',alerted=0,problem=?
                           WHERE attempt=? AND state='creating'""",
                           ("Не удалось подтвердить номер платежа. Сверь кабинет ЮKassa.",inv["attempt"]))
            return
        obj=await api(auth,"payments",payload(inv),inv["attempt"])
        record(inv["attempt"],obj,is_get=False)


async def issue(request):
    import shop
    shop.admin(request)
    data=await shop.payload(request)
    ref=int(request.match_info["id"])
    with closing(database.get_connection()) as db:
        kind=selected(db)
        manual=external(db)
        via=browser(db)
        previous=invoice(db,ref)
        if previous:
            if link(previous):
                return web.json_response({"url":link(previous)})
            raise web.HTTPConflict(text="Этот платёж уже создан. Обнови карточку заказа.")
    if data.get("provider",kind)!=kind:
        raise web.HTTPConflict(text="Способ оплаты изменился. Обнови заказ.")
    if kind=="rk":
        return await robopay.issue(request)
    if kind!="yk" or data.get("provider")!="yk" or data.get("retail") is not True:
        raise web.HTTPConflict(text="Выбери ЮKassa и подтверди оплату физлицом.")
    sber=data.get("sberpay") is True
    if data.get("external_receipt",False) is not manual or data.get("browser_receipt",False) is not via:
        raise web.HTTPConflict(text="Способ выдачи чека изменился. Обнови заказ и проверь его ещё раз.")
    try:
        auth=credentials()
        has_sber=await check_store(auth)
        if sber and not has_sber:
            raise Problem("Магазин пока не подтвердил SberPay.")
        if not (manual or via):
            await check_npd()
        with closing(database.get_connection()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            if selected(db)!="yk" or credentials()!=auth or external(db)!=manual or browser(db)!=via:
                raise Problem("Настройки изменились. Обнови карточку.")
            order=db.execute("SELECT * FROM live_orders WHERE id=?",(ref,)).fetchone()
            if not order:
                raise web.HTTPNotFound()
            d=json.loads(order["details"])
            reason=blocked(order,d,manual,via,device.state(db)["ready"])
            if reason:
                raise Problem(reason)
            amount=finance.cents(d["total"])
            if data.get("total")!=d["total"] or amount<=finance.delivery_fee(d):
                raise Problem("Обнови сумму заказа.")
            if robopay.invoice(db,ref) or invoice(db,ref):
                raise Problem("По заказу есть счёт. Обнови карточку.")
            if order["user_id"]<0:
                from website import contact
                contact(d)
            nonce=uuid.uuid4().hex
            now=int(time.time())
            db.execute("""INSERT INTO yk_invoice(attempt,ref,merchant,amount,created,state,due,external_receipt,via_browser,sberpay)
                       VALUES(?,?,?,?,?,'creating',?,?,?,?)""",(nonce,ref,auth[0],amount,now,now+30,int(manual),int(via),int(sber)))
            inv=invoice(db,ref)
        try:
            await reconcile(inv)
        except Problem as e:
            failure(inv,str(e),isinstance(e,Rejected))
            raise
        with closing(database.get_connection()) as db:
            inv=invoice(db,ref)
            if not link(inv):
                raise Problem("Проверяем платёж. Обнови карточку заказа.")
            return web.json_response({"url":link(inv)})
    except Problem as e:
        raise web.HTTPConflict(text=str(e)) from None


async def poll():
    now=int(time.time())
    with closing(database.get_connection()) as db,db:
        due=db.execute("""SELECT attempt FROM yk_invoice WHERE state IN ('creating','pending')
                       AND due<=? ORDER BY due,created LIMIT 8""",(now,)).fetchall()
        jobs=[]
        for r in due:
            if db.execute("""UPDATE yk_invoice SET due=? WHERE attempt=? AND due<=?
                       AND state IN ('creating','pending')""",(now+30,r[0],now)).rowcount:
                jobs.append(db.execute("SELECT * FROM yk_invoice WHERE attempt=?",(r[0],)).fetchone())
    async def run(inv):
        try:
            await reconcile(inv)
        except Problem as e:
            failure(inv,str(e))
        except Exception as e:
            logging.warning("YooKassa status check failed (%s)",type(e).__name__)
            failure(inv,"Проверь сверку платежа на сервере.")
    await asyncio.gather(*(run(inv) for inv in jobs))


async def notify(bot):
    now=int(time.time())
    with closing(database.get_connection()) as db,db:
        device.maintenance(db,now)
        warn=False
        if ((selected(db)=="yk" and browser(db)) or db.execute("""SELECT 1 FROM yk_invoice
                WHERE via_browser=1 AND state IN ('creating','pending')""").fetchone()):
            if not device.state(db)["ready"]:
                warn=db.execute("UPDATE receipt_device SET warned=? WHERE warned<?",(now,now-3600)).rowcount
        alert=db.execute("""SELECT * FROM yk_invoice WHERE alerted=0 AND alert_due<=?
             AND (state IN ('paid','review','canceled') OR (state IN ('creating','pending') AND failures>=3))
             ORDER BY created LIMIT 1""",(now,)).fetchone()
        if alert:
            db.execute("UPDATE yk_invoice SET alert_due=? WHERE attempt=?",(now+180,alert["attempt"]))
        inv=db.execute("""SELECT * FROM yk_invoice WHERE state='pending' AND url IS NOT NULL
            AND notified=0 AND failures=0 AND send_due<=? ORDER BY send_due,created LIMIT 1""",(now,)).fetchone()
        if inv:
            order=db.execute("SELECT * FROM live_orders WHERE id=?",(inv["ref"],)).fetchone()
            if (not order or order["cancelled"] or order["paid_at"] or order["personal_erased_at"] or not link(inv)
                    or (order["user_id"]>0 and not profiles.enabled(db,order["user_id"]))):
                db.execute("UPDATE yk_invoice SET notified=-1 WHERE attempt=?",(inv["attempt"],))
                inv=None
            else:
                db.execute("UPDATE yk_invoice SET send_due=? WHERE attempt=?",(now+180,inv["attempt"]))
        issue=db.execute("""SELECT y.attempt,y.ref,f.state FROM yk_invoice y
            JOIN fiscal_receipts f ON f.ref=y.ref AND f.yk_payment_id=y.payment_id
            WHERE y.state='paid' AND f.state IN ('failed','review','auth','hold')
            AND y.receipt_alert!=f.state AND y.receipt_due<=? LIMIT 1""",(now,)).fetchone()
        if issue:
            db.execute("UPDATE yk_invoice SET receipt_due=? WHERE attempt=?",(now+180,issue["attempt"]))
    if warn:
        try:
            await bot.send_message(config.ADMIN_ID,"Авточеки · проверь программу и вход в «Мой налог». Новые ссылки с чеками через браузер приостановлены. По уже отправленным ссылкам возможна оплата. Проверь чеки.",parse_mode=None)
        except Exception as e:
            logging.warning("Receipt browser alert (%s)",type(e).__name__)
            with closing(database.get_connection()) as db,db:
                db.execute("UPDATE receipt_device SET warned=? WHERE warned=?",(now-3420,now))
    if issue:
        msg=f'ЮKassa · {numbering.code(issue["ref"])} · {receipts.STATES[issue["state"]]}. Проверь чек в заказе.'
        await bot.send_message(config.ADMIN_ID,msg,parse_mode=None)
        with closing(database.get_connection()) as db,db:
            db.execute("UPDATE yk_invoice SET receipt_alert=? WHERE attempt=?",(issue["state"],issue["attempt"]))
    if inv:
        service="SberPay через ЮKassa" if inv["sberpay"] else "ЮKassa"
        msg=f'КРУГ · заказ {numbering.code(inv["ref"])}\nОплатить {amount_text(inv["amount"])} ₽ через {service}\n{link(inv)}'
        if order["user_id"]>0:
            await bot.send_message(order["user_id"],msg,parse_mode=None,disable_web_page_preview=True)
        else:
            from website import contact
            await asyncio.to_thread(verification.mail_message,contact(json.loads(order["details"])),
                                    "КРУГ · ссылка на оплату",msg)
        with closing(database.get_connection()) as db,db:
            db.execute("UPDATE yk_invoice SET notified=1 WHERE attempt=?",(inv["attempt"],))
    if alert:
        label={"paid":"Оплачено","canceled":"Платёж отменён","review":"Нужна сверка"}.get(
            alert["state"],"Нет подтверждения")
        msg=f'ЮKassa · {numbering.code(alert["ref"])} · {label} · {amount_text(alert["amount"])} ₽'
        if alert["state"]=="paid" and alert["external_receipt"]:
            msg+="\nРучной чек. Проверь доход в «Моём налоге» и сразу прикрепи ссылку на чек в заказе."
        if alert["problem"]:
            msg+="\n"+alert["problem"]
        await bot.send_message(config.ADMIN_ID,msg,parse_mode=None)
        with closing(database.get_connection()) as db,db:
            db.execute("UPDATE yk_invoice SET alerted=1 WHERE attempt=? AND state=?",
                       (alert["attempt"],alert["state"]))


async def worker(app):
    import promo_recipients
    async def loop(callback,delay):
        while True:
            try:
                await callback()
            except Exception as e:
                logging.warning("YooKassa worker (%s)",type(e).__name__)
            await asyncio.sleep(delay)
    jobs=[asyncio.create_task(loop(poll,2)),asyncio.create_task(loop(lambda:notify(app[promo_recipients.BOT]),3))]
    try:
        yield
    finally:
        for task in jobs:
            task.cancel()
        for task in jobs:
            with suppress(asyncio.CancelledError):
                await task
