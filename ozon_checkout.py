"""Buyer quotes and paid, manager-initiated Ozon shipments."""
import asyncio
import gzip
import json
import re
import time
import uuid
from contextlib import closing, asynccontextmanager
from datetime import datetime, timedelta, timezone

import aiohttp
from aiohttp import web
from cryptography.fernet import InvalidToken
import cdek
import postal_checkout as post
import database
import finance
import ozon_delivery as oz

SCOPES = [*oz.SCOPES, "delivery-api.posting"]
_consent = "ozon-2026-12-18"
_verified = None
_lookup = (None, {})
_lock = asyncio.Lock()


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS oz_shipping(
        ref INTEGER PRIMARY KEY, recipient BLOB NOT NULL,
        idem TEXT UNIQUE NOT NULL, cutoff TEXT, order_number TEXT,
        packages TEXT NOT NULL DEFAULT '[]', checked INTEGER DEFAULT 0)""")


def ready():
    return bool(_verified and oz.path().is_file() and _verified[1] > time.monotonic() and oz._directory
                and oz._directory[0] == _verified[0] and time.monotonic()-oz._directory[1] < 86400)


async def verify(keys):
    global _verified
    if not keys.get("method"):
        return False
    try:
        await oz.authorize(keys, SCOPES)
    except web.HTTPConflict:
        _verified = None
        return False
    _verified = ((keys["client_id"], keys["method"]), time.monotonic()+1800)
    return True


@asynccontextmanager
async def session(keys, posting=False):
    try:
        async with asyncio.timeout(18):
            token = await oz.authorize(keys, SCOPES if posting else oz.SCOPES)
            async with aiohttp.ClientSession(headers={"Authorization":"Bearer "+token}) as client:
                yield client
    except (TimeoutError, aiohttp.ClientError, KeyError, ValueError, TypeError, ArithmeticError, IndexError):
        raise web.HTTPConflict(text="Не удалось проверить ответ Ozon. Обновите статус и повторите попытку.") from None


def cutoff():
    return (datetime.now(timezone.utc)+timedelta(days=1)).strftime("%Y-%m-%dT09:00:00Z")


def shipment(rec, date):
    boxes = cdek.boxes(rec["qty"])
    value = rec["goods"]
    postings = []
    for i, box in enumerate(boxes):
        n = min(rec["qty"]-i*5, 5)
        portion = value if i==len(boxes)-1 else rec["goods"]*n//rec["qty"]
        value -= portion
        postings.append(dict(request_id=101+i, shipment_method_id=int(rec["method"]), cutoff_at=date,
            dimensions=dict(weight_g=box["weight"], **{k+"_mm":box[k]*10 for k in ("length","width","height")}),
            declared_value=dict(amount=f"{portion//100}.{portion%100:02d}",currency_code="RUB")))
    return dict(recipient={"phone_number":rec["phone"]},postings=postings,
                delivery={"delivery_point":{"delivery_point_id":int(rec["point"])}})


async def estimate(client, payload):
    if (await oz.query(client,"delivery/check-client",payload["recipient"])).get("can_be_delivered") is not True:
        raise web.HTTPConflict(text="Проверьте телефон, привязанный к Ozon, или выберите СДЭК.")
    result = await oz.query(client,"order/checkout",payload)
    pending = {str(p["request_id"]) for p in payload["postings"]}
    cost = insurance = days = 0
    for row in result["results"]:
        if row.get("error"):
            raise web.HTTPConflict(text="Ozon не подтвердил доставку. Выберите другой ПВЗ.")
        pending.remove(str(row["request_id"]))
        p = row["posting"]
        cost += finance.cents(oz.price(p["estimated_delivery_cost"]))
        insurance += finance.cents(oz.price(p["estimated_insurance_cost"]))
        days = max(days,int(p["estimated_delivery_days"]))
    if pending or cost+insurance<=0:
        raise ValueError()
    return dict(cost=cost,insurance=insurance,days=days,fee=cost+insurance)


async def address(keys, code):
    global _lookup
    cache = oz._directory
    if not ready() or cache[0]!=(keys["client_id"],keys["method"]):
        raise web.HTTPConflict(text="Справочник обновляется. Повторите расчёт.")
    async with _lock:
        if _lookup[0]!=cache[:2]:
            def parse():
                return {p["code"]:p["address"] for p in json.loads(gzip.decompress(cache[2]))["points"]}
            _lookup = cache[:2], await asyncio.to_thread(parse)
        if code not in _lookup[1]:
            raise web.HTTPConflict(text="Выберите действующий ПВЗ.")
        return _lookup[1][code]


async def buyer(request):
    import shop
    uid = shop.identity(request)["id"]
    data = await shop.payload(request)
    op = data.get("op")
    if op=="track":
        return await track(uid, data)
    if not ready():
        raise web.HTTPConflict(text="Ozon пока недоступен. Выберите СДЭК или повторите позже.")
    if op=="tile":
        return await cdek.tile(data)
    keys = oz.read()
    shop.limit_requests(uid,"oz-shop",12)
    if op=="directory":
        return oz.directory({"method":keys.get("method")})
    if op!="quote" or data.get("permission")!=_consent:
        raise web.HTTPBadRequest(text="Подтвердите передачу данных в Ozon.")
    with closing(database.get_connection()) as db:
        _, totals, _ = shop.order_totals(db,data,uid,request.get("limit_owner"))
    if not totals["reserved"] or not 1<=totals["quantity"]<=10 or totals["total"]<=0:
        raise web.HTTPConflict(text="Ozon доступен для заказов с резервом до 10 пластинок.")
    phone = re.sub(r"[ ()-]","",str(data.get("phone","")))
    name = data.get("name")
    if not re.fullmatch(r"(?:\+7|8)[0-9]{10}",phone) or not isinstance(name,str) or not re.fullmatch(r"[а-яёА-ЯЁa-zA-Z .’'-]{3,100}",name) or len(name.split())<2:
        raise web.HTTPBadRequest(text="Укажите фамилию, имя и российский номер телефона Ozon.")
    code = str(oz.identifier(data.get("point")))
    rec = dict(uid=uid, client=keys["client_id"],method=keys["method"],name=name.strip(),
               phone="+7"+phone[-10:],address=await address(keys,code),point=code,permission=_consent,
               qty=totals["quantity"],goods=finance.cents(totals["total"]))
    async with session(keys) as client:
        summary = await estimate(client,shipment(rec,cutoff()))
    rec.update(summary)
    token = oz.vault().encrypt(json.dumps(rec,ensure_ascii=False).encode()).decode()
    return web.json_response(dict(**summary,token=token,address=rec["address"],goods=rec["goods"]))


def attach(data, totals, uid):
    if data.get("carrier","cdek")=="cdek":
        return None
    if type(data.get("expected_total")) not in (int,float):
        raise web.HTTPConflict(text="Подтвердите сумму с доставкой.")
    if data.get("carrier") not in ("ozon","postal"):
        raise web.HTTPBadRequest()
    try:
        token = data["oz_quote"].encode()
        rec = json.loads(oz.vault().decrypt(token,ttl=1800))
        if data["carrier"]=="postal":
            if (post.valid(rec) and rec["uid"]==uid and rec["qty"]==totals["quantity"] and totals["reserved"]
                    and rec["goods"]==finance.cents(totals["total"])):
                # Preserve the shared prepaid shipping fields used by existing accounting.
                totals.update(carrier="postal",oz_fee=rec["fee"],oz_insurance=0,oz_days=rec["days"],
                              total=(rec["goods"]+rec["fee"])/100)
                return token
            raise web.HTTPConflict(text="Обновите расчёт Почты.")
        keys = oz.read()
        if (not rec.get("carrier") and ready() and rec["uid"]==uid and rec["qty"]==totals["quantity"] and totals["reserved"]
            and rec["goods"]==finance.cents(totals["total"]) and rec["permission"]==_consent
            and rec["method"]==keys["method"] and rec["client"]==keys["client_id"]):
            totals.update(oz_fee=rec["fee"],oz_insurance=rec["insurance"],oz_days=rec["days"],
                          total=(rec["goods"]+rec["fee"])/100)
            return token
    except (InvalidToken,KeyError,AttributeError,TypeError):
        pass
    raise web.HTTPConflict(text="Обновите расчёт доставки и проверьте итоговую сумму.")


def store(db, ref, token):
    if token:
        prefix = "post-" if json.loads(oz.vault().decrypt(token)).get("carrier")=="postal" else ""
        db.execute("INSERT INTO oz_shipping(ref,recipient,idem) VALUES(?,?,?)",(ref,token,prefix+str(uuid.uuid4())))


def record(db, ref):
    return db.execute("SELECT * FROM oz_shipping WHERE ref=?",(ref,)).fetchone()


def view(db,ref,manager=False):
    row = record(db,ref)
    if not row:
        return None
    rec = json.loads(oz.vault().decrypt(row["recipient"]))
    result = dict(address=rec["address"],packages=json.loads(row["packages"]),fee=rec["fee"],
                  order=row["order_number"],pending=bool(row["cutoff"] and not row["order_number"]))
    if rec.get("carrier")=="postal":
        result.update(carrier="postal", packages=post.public(result["packages"]))
    if manager:
        result.update(name=rec["name"],phone=rec["phone"],point=rec["point"],cutoff=row["cutoff"])
    return result


def guard(db, row):
    item = record(db,row["id"])
    if item and item["cutoff"] and not row["completed_at"] and not all_cancelled(item):
        raise web.HTTPConflict(text="Сначала проверьте и отмените отправления у перевозчика, затем обновите статус.")


def all_cancelled(item):
    packages = json.loads(item["packages"])
    return bool(packages) and all(p["status"]=="canceled" for p in packages)


async def call(client, endpoint, data, idem=None):
    if endpoint not in ("order/create","posting/approve","posting/info","posting/label"):
        raise ValueError()
    url = oz.URL("https://api-delivery.ozon.ru/v1/"+endpoint)
    for _ in range(4):
        async with client.post(url,json=data,headers={"Idempotency-Key":idem} if idem else {},
                               allow_redirects=False) as r:
            if r.status in (301,302,303,307,308):
                redirect = url.join(oz.URL(r.headers["Location"]))
                if redirect.origin()!=url.origin() or redirect.user or redirect.password or redirect.path!=url.path:
                    raise ValueError()
                url = redirect
                continue
            if r.status not in (200,204):
                raise web.HTTPConflict(text=f"Ozon · {endpoint} · HTTP {r.status}. Проверьте права, баланс и статус в кабинете.")
            if endpoint=="posting/label":
                pdf = await r.read()
                if not pdf.startswith(b"%PDF-"):
                    raise ValueError()
                return web.Response(body=pdf,content_type="application/pdf",
                                    headers={"Content-Disposition":"attachment; filename=ozon.pdf"})
            if endpoint=="posting/approve":
                return {}
            return await r.json(content_type=None)
    raise ValueError()


def save_packages(ref,packages):
    with closing(database.get_connection()) as db,db:
        db.execute("UPDATE oz_shipping SET packages=?,checked=? WHERE ref=?",
                   (json.dumps(packages),int(time.time()),ref))


async def refresh(client, ref, packages):
    numbers = [p["number"] for p in packages]
    info = await call(client,"posting/info",{"posting_numbers":numbers})
    statuses = {p["posting_number"]:p["status"] for p in info["postings"]}
    for p in packages:
        p["status"] = statuses[p["number"]]
    save_packages(ref,packages)


_busy = set()


async def track(uid,data):
    import shop
    ref = oz.identifier(data.get("ref"))
    shop.limit_requests(uid,"oz-status",12)
    with closing(database.get_connection()) as db:
        raw = db.execute("""SELECT s.* FROM oz_shipping s JOIN live_orders o ON o.id=s.ref
            WHERE s.ref=? AND s.idem NOT LIKE 'post-%' AND o.user_id=? AND (o.paid_at IS NOT NULL OR o.deferred_at IS NOT NULL) AND o.cancelled=0""",(ref,uid)).fetchone()
        if not raw or not raw["order_number"]:
            raise web.HTTPNotFound()
        packages = json.loads(raw["packages"])
    if ref not in _busy and time.time()-raw["checked"]>30:
        _busy.add(ref)
        try:
            async with session(oz.read(),True) as client:
                await refresh(client,ref,packages)
        finally:
            _busy.discard(ref)
    return web.json_response({"packages":packages})


async def manage(request):
    import shop
    shop.admin(request)
    ref = int(request.match_info["id"])
    data = await shop.payload(request)
    if ref in _busy:
        raise web.HTTPConflict(text="Запрос уже выполняется. Обновите карточку.")
    _busy.add(ref)
    try:
        return await dispatch(ref,data,request.path.endswith("/postal"))
    finally:
        _busy.discard(ref)


async def dispatch(ref,data,postal=False):
    import profiles
    op = data.get("op")
    with closing(database.get_connection()) as db:
        row = db.execute("SELECT * FROM live_orders WHERE id=?",(ref,)).fetchone()
        raw = record(db,ref)
        if not raw or not row or not (row["paid_at"] or row["deferred_at"]) or row["cancelled"] or row["completed_at"] or row["personal_erased_at"]:
            raise web.HTTPConflict(text="Нужен действующий оплаченный заказ.")
        if op=="create" and profiles.stage(db,row)!="production":
            raise web.HTTPConflict(text="Сначала возьмите заказ в производство.")
        rec = json.loads(oz.vault().decrypt(raw["recipient"]))
    if postal != (rec.get("carrier")=="postal"):
        raise web.HTTPNotFound()
    if postal:
        return await post.dispatch(ref,data,raw,rec)
    keys = oz.read()
    if keys["client_id"]!=rec["client"]:
        raise web.HTTPConflict(text="Проверьте подключённый кабинет Ozon.")
    packages = json.loads(raw["packages"])
    async with session(keys,True) as client:
        if op=="create" and not packages:
            date = raw["cutoff"] or cutoff()
            body = shipment(rec,date)
            if raw["cutoff"] and datetime.strptime(date,"%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)<=datetime.now(timezone.utc):
                raise web.HTTPConflict(text="Дата отгрузки прошла. Проверьте заказ в кабинете Ozon перед дальнейшими действиями.")
            if not raw["cutoff"]:
                quote = await estimate(client,body)
                if quote["fee"]!=rec["fee"] and data.get("accepted")!=quote["fee"]:
                    return web.json_response({"changed":quote["fee"]})
                with closing(database.get_connection()) as db, db:
                    db.execute("BEGIN IMMEDIATE")
                    if not db.execute("""UPDATE oz_shipping SET cutoff=? WHERE ref=? AND cutoff IS NULL
                            AND EXISTS(SELECT 1 FROM live_orders WHERE id=? AND cancelled=0 AND (paid_at IS NOT NULL OR deferred_at IS NOT NULL)
                            AND completed_at IS NULL AND personal_erased_at IS NULL)""",(date,ref,ref)).rowcount:
                        raise web.HTTPConflict(text="Обновите карточку заказа.")
                    db.execute("UPDATE finance_orders SET freight=?,revision=revision+1 WHERE ref=?",
                               (quote["fee"],ref))
            body["recipient"]["full_name"] = rec["name"]
            body["order_external_id"] = "kroog-"+raw["idem"]
            for i,p in enumerate(body["postings"]):
                p.update(posting_external_id=body["order_external_id"]+"-"+str(i+1),description="Виниловые пластинки")
            result = await call(client,"order/create",body,raw["idem"])
            numbers = {str(p["request_id"]):p["posting_number"] for p in result["postings"]}
            packages = [dict(number=numbers[str(p["request_id"])],status="created") for p in body["postings"]]
            if len(set(p["number"] for p in packages))!=len(packages) or not result["order_number"]:
                raise ValueError()
            with closing(database.get_connection()) as db,db:
                db.execute("UPDATE oz_shipping SET order_number=?,packages=? WHERE ref=? AND order_number IS NULL",
                           (result["order_number"],json.dumps(packages),ref))
        elif op=="create":
            return web.json_response({"ok":True})
        elif not packages:
            raise web.HTTPConflict(text="Сначала создайте отправление.")
        elif op=="status":
            await refresh(client,ref,packages)
        elif op=="label":
            number = data.get("number")
            if not any(p["number"]==number and p["status"]=="ready_for_shipping" for p in packages):
                raise web.HTTPConflict(text="Сначала обновите статус готовности к отгрузке.")
            return await call(client,"posting/label",{"posting_number":number})
        elif op!="approve":
            raise web.HTTPBadRequest()
        if op in ("create","approve"):
            if op=="approve":
                await refresh(client,ref,packages)
            for p in packages:
                if p["status"] in ("created","forming_failed"):
                    await call(client,"posting/approve",{"posting_number":p["number"]})
                    p["status"]="forming"
                    save_packages(ref,packages)
    return web.json_response({"ok":True})


async def monitor(app):
    async def loop():
        global _verified
        while True:
            try:
                keys = oz.read() if oz.path().is_file() else {}
                if keys.get("method"):
                    await verify(keys)
                else:
                    _verified = None
            except (web.HTTPException, OSError, ValueError):
                _verified = None
            await asyncio.sleep(900)
    task = asyncio.create_task(loop())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)
