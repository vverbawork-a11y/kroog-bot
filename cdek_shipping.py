"""CDEK Internet shop. Prepaid delivery for new orders, preserve previously agreed terms."""
import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
import time
from contextlib import closing
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from uuid import UUID

import aiohttp
from aiohttp import web
from cryptography.fernet import InvalidToken

import cdek
import cdek_setup
import database
import profiles


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS cdek_shipments(
        ref INTEGER PRIMARY KEY, im TEXT UNIQUE NOT NULL, account TEXT NOT NULL,
        uuid TEXT, track TEXT, status TEXT NOT NULL, fee INTEGER NOT NULL,
        tariff INTEGER NOT NULL, places INTEGER NOT NULL, checked INTEGER NOT NULL,
        origin TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS cdek_origin(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), code TEXT NOT NULL)""")


def record(db, ref):
    return db.execute("SELECT * FROM cdek_shipments WHERE ref=?", (ref,)).fetchone()


def guard(db, row):
    if not row["completed_at"] and record(db, row["id"]):
        raise web.HTTPConflict(text="Есть накладная СДЭК. Для изменений сначала отмените её в СДЭК и обновите статус.")


def change_account(db, keys=None):
    if db.execute("""SELECT 1 FROM cdek_shipments s JOIN live_orders o ON o.id=s.ref
                     WHERE o.completed_at IS NULL AND s.account<>? LIMIT 1""",
                  (account(keys) if keys else "",)).fetchone():
        raise web.HTTPConflict(text="Сначала завершите открытые отправления СДЭК.")


def view(db, ref, manager=False):
    r = record(db, ref)
    if not r:
        return None
    result = dict(track=r["track"], fee=r["fee"])
    if manager:
        result.update(status=r["status"], im=r["im"], origin=r["origin"],
                      places=r["places"], commission=commission(r["fee"]))
    return result


def commission(fee):
    # Estimate only. Never added to the order, declared value or amount due.
    return (5 * fee + 50) // 100


def account(keys):
    return hashlib.sha256(keys["client_id"].encode()).hexdigest()


def credentials():
    if not cdek_setup.path().is_file():
        raise web.HTTPConflict(text="Подключите СДЭК в настройках склада.")
    return cdek_setup.read()


def signed(data):
    return cdek_setup.vault().encrypt(json.dumps(data).encode()).decode()


def unpack(token):
    try:
        if isinstance(token, str) and len(token) < 4096:
            return json.loads(cdek_setup.vault().decrypt(token.encode(), ttl=900))
    except (InvalidToken, ValueError):
        pass
    raise web.HTTPConflict(text="Расчёт устарел. Обновите стоимость доставки.")


def cents(value):
    try:
        n = Decimal(str(value))
        if n.is_finite() and 0 < n < 1_000_000:
            return int((100*n).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    except InvalidOperation:
        pass
    return 0


def uuid(value):
    try:
        return str(UUID(str(value)))
    except ValueError:
        raise web.HTTPConflict(text="СДЭК ещё не присвоил номер. Обновите статус позже.") from None


_token = None
_auth = asyncio.Lock()


async def access(client, keys):
    global _token
    fingerprint = hashlib.sha256(json.dumps(keys, sort_keys=True).encode()).digest()
    async with _auth:
        if _token and _token[0] == fingerprint and _token[1] > time.monotonic():
            return _token[2]
        async with client.post(cdek.API+"oauth/token", allow_redirects=False,
                               data=dict(grant_type="client_credentials", **keys)) as res:
            if res.status != 200:
                raise web.HTTPConflict(text="Проверьте подключение СДЭК в настройках.")
            data = await res.json(content_type=None)
        token = data.get("access_token")
        if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,8192}", token):
            raise ValueError()
        _token = fingerprint, time.monotonic()+max(0, min(900, int(data.get("expires_in", 60))-30)), token
        return token


async def call(keys, path, body=None, params=None, pdf=False):
    global _token
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=7)) as client:
            token = await access(client, keys)
            async with client.request("GET" if body is None else "POST", cdek.API+path,
                                      headers={"Authorization":"Bearer "+token}, allow_redirects=False,
                                      json=body, params=params) as res:
                if res.status == 401:
                    _token = None
                if pdf:
                    if res.status != 200:
                        raise ValueError()
                    raw = bytearray()
                    async for chunk in res.content.iter_chunked(65536):
                        raw.extend(chunk)
                        if len(raw) > 12*1024*1024:
                            raise ValueError()
                    if not raw.startswith(b"%PDF-"):
                        raise ValueError()
                    return bytes(raw)
                data = await res.json(content_type=None)
                if path == "deliverypoints" and res.status == 200 and isinstance(data, list):
                    return data
                if not isinstance(data, dict):
                    raise ValueError()
                if not 200 <= res.status < 300:
                    if path == "orders" and body and res.status in (400, 422) and data.get("requests"):
                        return data
                    raise ValueError()
                return data
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, TypeError, AttributeError):
        raise web.HTTPBadGateway(text="Нет подтверждения от СДЭК. Обновите статус чуть позже.") from None


def packs(db, row):
    pack = cdek.parcel(db, row)
    return [pack] if pack else cdek.boxes(row["quantity"])


def office(db):
    r = db.execute("SELECT code FROM cdek_origin WHERE singleton=1").fetchone()
    return r[0] if r else None


_reception = set()
_reception_time = 0


async def origins(keys):
    # Some versions of the XML feed omit the reception flag. Verify via the v2 directory.
    global _reception, _reception_time
    points = [p for p in cdek._points.values() if p["city_id"] == 44] if cdek.available() else []
    if points and not any(p.get("reception") for p in points) and _reception_time < time.monotonic():
        codes = set()
        for page in range(10):
            data = await call(keys, "deliverypoints", params=dict(city_code=44, type="PVZ",
                              is_reception="true", size=500, page=page))
            if not isinstance(data, list):
                break
            before = len(codes)
            codes.update(p["code"] for p in data if p.get("code") and p.get("is_reception",True))
            if len(data) < 500 or len(codes) == before:
                break
        _reception, _reception_time = codes, time.monotonic()+3600
    return [dict(code=p["code"], address=p["address"]) for p in points
            if p.get("reception") or p["code"] in _reception]


def validate_origin(code, boxes):
    p = cdek.selected(code, None)
    if p["city_id"] != 44 or not (p.get("reception") or code in _reception) or not all(cdek.fits(p, box) for box in boxes):
        raise web.HTTPConflict(text="Выберите пункт приёма в Москве, подходящий по весу.")
    return p


def check_point(code, boxes, prepaid=False):
    p = cdek.selected(code, None)
    if not prepaid and not p.get("cod",True):
        raise web.HTTPConflict(text="Пункт не принимает оплату при получении. Выберите другой пункт.")
    if not boxes or any(not cdek.fits(p, box) for box in boxes):
        raise web.HTTPConflict(text="Пункт не подходит по весу. Выберите другой пункт.")
    return p


async def calculate(keys, point, boxes, goods, origin=None):
    payload = dict(type=1, from_location={"code":44}, to_location={"code":point["city_id"]},
                   delivery_point=point["code"], packages=boxes)
    if origin:
        payload["shipment_point"] = origin
    if goods:
        payload["services"] = [dict(code="INSURANCE", parameter=str(goods))]
    data = await call(keys, "calculator/tarifflist", payload)
    preferred = os.getenv("KROOG_CDEK_TARIFF", "")
    allowed = {int(preferred)} if preferred.isdigit() else {136, 234, 483}
    choices = [(cents(v.get("total_sum") or v.get("delivery_sum")), v["tariff_code"], v)
               for v in data.get("tariff_codes") or [] if isinstance(v, dict)
               and v.get("delivery_mode") == 4 and v.get("tariff_code") in allowed]
    choices = [x for x in choices if x[0]]
    if not choices:
        raise web.HTTPConflict(text="Для этого пункта и упаковки нет тарифа СДЭК от пункта до пункта.")
    _, code, option = min(choices, key=lambda x:x[:2])
    rate = await call(keys, "calculator/tariff", dict(payload, tariff_code=code))
    price = cents(rate.get("total_sum"))
    if not price or rate.get("errors") or rate.get("delivery_mode", 4) != 4:
        raise web.HTTPConflict(text="СДЭК не подтвердил итоговую стоимость. Повторите расчёт.")
    days = [rate.get(k, option.get(k)) for k in ("period_min", "period_max")]
    if not all(type(d) is int and 0 <= d <= 365 for d in days) or days[0] > days[1]:
        days = []
    return dict(name=option.get("tariff_name") or "СДЭК", tariff=code, fee=price, cost=price/100, days=days)


async def estimate(point, boxes, goods, origin, row=None):
    try:
        keys = credentials()
        rate = await calculate(keys, point, boxes, goods, origin)
        if row:
            rate["token"] = signed(["buyer", row["id"], row["user_id"], point["code"], rate["fee"]])
        return rate
    except (web.HTTPException, TypeError, ValueError, KeyError):
        return None


def attach(data, totals, uid):
    """Bind the server quote to this buyer, point, parcel count, merchandise and contract."""
    if data.get("carrier","cdek") != "cdek":
        return
    # Older, manually agreed requests without a checkout total may exist on offline installations.
    if not cdek_setup.path().is_file() and not any(k in data for k in ("carrier","cdek_quote","expected_total")):
        return
    goods = cents(totals["total"])
    check = unpack(data.get("cdek_quote"))
    if (not isinstance(data.get("cdek_point"),str) or not goods or len(check)!=7
            or check[:-1] != ["checkout",uid,data["cdek_point"],totals["quantity"],goods,account(credentials())]
            or type(data.get("expected_total")) not in (int,float)):
        raise web.HTTPConflict(text="Обновите расчёт СДЭК и проверьте итоговую сумму.")
    totals.update(carrier="cdek", cdek_fee=check[-1], total=(goods+check[-1])/100)


def accept(data, fields, row):
    if data.get("rate_token"):
        check = unpack(data["rate_token"])
        if check[:4] != ["buyer", row["id"], row["user_id"], fields.get("pvz")]:
            raise web.HTTPConflict(text="Пункт изменился. Обновите стоимость доставки.")
        fields["fee"] = check[4]


def snapshot(db, ref, origin, keys):
    import shop
    r = db.execute("SELECT * FROM live_orders WHERE id=?", (ref,)).fetchone()
    if not r or not (r["paid_at"] or r["deferred_at"]) or r["pickup"] or r["personal_erased_at"] or -(1<<61) < r["user_id"] <= 0 or profiles.stage(db,r) != "production":
        raise web.HTTPConflict(text="Нужен оплаченный заказ в производстве с доставкой СДЭК.")
    guard(db, r)
    order = json.loads(r["details"])
    if order.get("oz_fee") or order.get("proof") or order.get("carrier","cdek") != "cdek":
        raise web.HTTPConflict(text="Проверьте способ доставки.")
    d = db.execute("SELECT * FROM shop_delivery WHERE order_id=?", (ref,)).fetchone()
    if not d or not d["fields"] or d["consent_version"] != shop.DELIVERY_CONSENT:
        raise web.HTTPConflict(text="Дождитесь подтверждения получателя.")
    fields = json.loads(d["fields"])
    boxes = packs(db, r)
    prepaid = order.get("cdek_fee",0)
    if r["deferred_at"] and not prepaid:
        raise web.HTTPConflict(text="Проверь тариф доставки за счёт мастерской.")
    if prepaid and fields.get("pvz") != order.get("cdek_point",{}).get("code"):
        raise web.HTTPConflict(text="Пункт отличается от оплаченного.")
    delivery = check_point(fields.get("pvz"), boxes, prepaid=bool(prepaid))
    if (fields["city"], fields["pickup"]) != (delivery["city"], delivery["address"]):
        raise web.HTTPConflict(text="Адрес пункта изменился. Нужно новое подтверждение получателя.")
    sender = validate_origin(origin, boxes)
    if origin == delivery["code"]:
        raise web.HTTPConflict(text="Выберите разные пункты отправления и получения.")
    phone = re.sub(r"\D", "", fields["phone"])
    if not re.fullmatch(r"[78]?[0-9]{10}", phone) or len(fields["name"].split()) < 2:
        raise web.HTTPConflict(text="Получателю нужно указать фамилию, имя и российский номер телефона.")
    if not 1 <= r["quantity"] <= 500 or not cents(order["total"]):
        raise web.HTTPConflict(text="Проверьте тираж и стоимость заказа.")
    return dict(ref=ref, account=account(keys), boxes=boxes, quantity=r["quantity"],
                goods=(cents(order["total"])-prepaid)/100, items=order.get("items"), prepaid=prepaid, agreed=fields.get("fee"),
                revision=d["revision"], recipient=dict(name=fields["name"], phones=[dict(number="+7"+phone[-10:])]),
                origin=origin, sender=sender["address"], destination=delivery)


def digest(snap):
    return hashlib.sha256(json.dumps(snap, sort_keys=True).encode()).hexdigest()


def packages(snap):
    # Apportion the exact discounted goods value across units, with no cash due on any unit.
    qty = snap["quantity"]
    values = [max(1, line["per_piece"]) for line in snap.get("items") or []
              for _ in range(line["quantity"])]
    if len(values) != qty:
        values = [1]*qty
    total, subtotal = cents(snap["goods"]), sum(values)
    result = []
    pos = accum = assigned = 0
    for i, box in enumerate(snap["boxes"], 1):
        count = qty if len(snap["boxes"]) == 1 else min(5, qty-pos)
        if count < 1 or box["weight"] < count:
            raise web.HTTPConflict(text="Проверьте вес и количество мест.")
        items = []
        for j in range(count):
            accum += values[pos]
            share = (total*accum + subtotal//2)//subtotal
            pos += 1
            items.append(dict(name="Виниловая пластинка", ware_key=f"LP-{pos}", amount=1,
                              weight=min(200, box["weight"]//count),
                              cost=(share-assigned)/100, payment=dict(value=0, vat_rate=None)))
            assigned = share
        result.append(dict(box, number=str(i), items=items))
    if pos != qty or assigned != total:
        raise web.HTTPConflict(text="Проверьте количество мест.")
    return result


def payload(snap, im, tariff, fee):
    return dict(type=1, number=im, tariff_code=tariff, shipment_point=snap["origin"],
                delivery_point=snap["destination"]["code"], recipient=snap["recipient"],
                delivery_recipient_cost=dict(value=0 if snap.get("prepaid") else fee/100, vat_rate=None), packages=packages(snap))


async def preview(ref, origin, keys):
    with closing(database.get_connection()) as db:
        snap = snapshot(db, ref, origin, keys)
    packages(snap)
    rate = await calculate(keys, snap["destination"], snap["boxes"], snap["goods"], origin)
    fee = 0 if snap["prepaid"] else (snap["agreed"] or rate["fee"])
    return dict(rate=rate, boxes=snap["boxes"], sender=snap["sender"], goods=snap["goods"],
                destination=snap["destination"]["address"], prepaid=snap["prepaid"], agreed=bool(snap["prepaid"] or snap["agreed"]),
                commission=commission(fee), fee=fee,
                token=signed(["create", digest(snap), origin, rate["tariff"], fee]))


def validate_ship(db, ref, keys):
    r = record(db, ref)
    if not r or r["account"] != account(keys):
        raise web.HTTPConflict(text="Проверьте заказ и подключённый договор.")
    return r


def reconcile(ref, im, data, by_number=False):
    entity = data.get("entity") or {}
    if not isinstance(entity, dict) or (entity.get("number") or im) != im or (by_number and entity.get("number") != im):
        raise web.HTTPConflict(text="Не удалось сверить номер. Проверьте накладную в СДЭК.")
    uid = uuid(entity["uuid"]) if entity.get("uuid") else None
    track = str(entity.get("cdek_number") or "")
    if not re.fullmatch(r"[0-9]{6,24}", track):
        track = ""
    statuses = entity.get("statuses") or []
    status = (statuses[0].get("code") if statuses else None) or ("CREATED" if track else "PENDING")
    requests = [p for p in data.get("requests") or [] if p.get("type") == "CREATE"]
    rejected = any(p.get("state") == "INVALID" for p in requests)
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        old = record(db, ref)
        if not old or old["im"] != im or (uid and old["uuid"] and uid != old["uuid"]):
            raise web.HTTPConflict(text="Обновите карточку заказа.")
        if (rejected and not track and not old["track"]) or status in ("REMOVED", "DELETED", "CANCELED", "CANCELLED"):
            db.execute("DELETE FROM cdek_shipments WHERE ref=?", (ref,))
            return "СДЭК отклонил накладную. Проверьте получателя, пункты и упаковку." if rejected else "Отмена подтверждена СДЭК."
        if status=="PENDING" and old["track"]:
            return ""
        if uid or old["uuid"]:
            if old["track"] and track and track != old["track"]:
                raise web.HTTPConflict(text="Трек-номер изменился. Проверьте накладную в СДЭК.")
            db.execute("""UPDATE cdek_shipments SET uuid=COALESCE(uuid,?),track=COALESCE(track,?),
                       status=?,checked=? WHERE ref=?""",
                       (uid, track or None, status, int(time.time()), ref))
    return ""


async def refresh(ref, keys):
    with closing(database.get_connection()) as db:
        r = validate_ship(db, ref, keys)
    if r["uuid"]:
        data = await call(keys, "orders/"+uuid(r["uuid"]))
    else:
        data = await call(keys, "orders", params={"im_number":r["im"]})
    return reconcile(ref, r["im"], data, not r["uuid"])


async def create(ref, token, keys):
    check = unpack(token)
    if check[0] != "create":
        raise web.HTTPBadRequest()
    _, checksum, origin, tariff, fee = check
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        snap = snapshot(db, ref, origin, credentials())
        if digest(snap) != checksum or snap["account"] != account(keys):
            raise web.HTTPConflict(text="Заказ изменился. Проверьте расчёт заново.")
        im = f"KRG-{ref}-{secrets.token_hex(7)}"
        body = payload(snap, im, tariff, fee)
        # Commit before the network call. Never repeat an uncertain POST, even on restart.
        db.execute("""INSERT INTO cdek_shipments(ref,im,account,status,fee,tariff,places,checked,origin)
                      VALUES(?,?,?,'PENDING',?,?,?,?,?)""",
                   (ref, im, snap["account"], fee, tariff, len(snap["boxes"]), int(time.time()), origin))
        db.execute("INSERT OR REPLACE INTO cdek_origin VALUES(1,?)", (origin,))
    try:
        data = await call(keys, "orders", body)
        note = reconcile(ref, im, data)
        if note:
            return note
        return await refresh(ref, keys)
    except web.HTTPException:
        return "Запрос сохранён. Обновите статус, чтобы сверить номер со СДЭК."


async def document(ref, number, barcode=True):
    keys = credentials()
    with closing(database.get_connection()) as db:
        r = validate_ship(db, ref, keys)
        if not r["track"] or r["track"] != number:
            raise web.HTTPConflict(text="Обновите карточку и дождитесь трек-номера.")
    path = "print/barcodes" if barcode else "print/orders"
    body = dict(orders=[dict(order_uuid=uuid(r["uuid"]))], copy_count=1)
    if barcode:
        body.update(format="A6", lang="RUS")
    job = await call(keys, path, body)
    job_path = path+"/"+uuid((job.get("entity") or {}).get("uuid"))
    for delay in (.3, .65, 1, 1.4, 1.8):
        await asyncio.sleep(delay)
        result = await call(keys, job_path)
        entity = result.get("entity") or {}
        states = [p.get("state") for p in result.get("requests") or []]
        if "INVALID" in states:
            raise web.HTTPConflict(text="СДЭК отклонил запрос печати. Проверьте статус накладной.")
        ready = any(s.get("code") == "READY" for s in entity.get("statuses") or [])
        if entity.get("url") or "SUCCESSFUL" in states or ready:
            return await call(keys, job_path+".pdf", pdf=True)
    raise web.HTTPConflict(text="СДЭК ещё готовит документ. Повторите печать через минуту.")


async def manage(request):
    import shop
    shop.admin(request)
    shop.limit_requests(shop.identity(request)["id"], "cdek-shipping", 45)
    data = await shop.payload(request)
    ref = int(request.match_info["id"])
    op = data.get("op")
    keys = credentials()
    if op in ("origins", "preview", "create") and not cdek.available():
        await cdek.refresh()
    if op == "origins":
        points = await origins(keys)
        with closing(database.get_connection()) as db:
            return web.json_response(dict(saved=office(db), points=points))
    if op == "preview":
        return web.json_response(await preview(ref, data.get("origin"), keys))
    if op in ("create", "refresh"):
        note = await create(ref, data.get("token"), keys) if op == "create" else await refresh(ref, keys)
        with closing(database.get_connection()) as db:
            return web.json_response(dict(note=note, cs=view(db, ref, True)))
    if op in ("invoice", "barcode"):
        raw = await document(ref, data.get("number"), op=="barcode")
        return web.json_response({"pdf":base64.b64encode(raw).decode()})
    raise web.HTTPBadRequest()


async def monitor(app):
    """Retry reads only. An accepted POST can take time to acquire a tracking number."""
    async def loop():
        while True:
            await asyncio.sleep(90)
            if not cdek_setup.path().is_file():
                continue
            now = int(time.time())
            with closing(database.get_connection()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                rows = db.execute("""SELECT ref FROM cdek_shipments s JOIN live_orders o ON o.id=s.ref
                    WHERE o.completed_at IS NULL AND o.cancelled=0 AND o.personal_erased_at IS NULL
                    AND s.status<>'DELIVERED' AND s.checked < ? - CASE WHEN s.track IS NULL THEN 60 ELSE 3600 END
                    ORDER BY s.checked LIMIT 12""", (now,)).fetchall()
                db.executemany("UPDATE cdek_shipments SET checked=? WHERE ref=?", [(now,r[0]) for r in rows])
            for row in rows:
                try:
                    await refresh(row[0], credentials())
                except (web.HTTPException, TypeError, KeyError, ValueError, AttributeError):
                    continue
    task = asyncio.create_task(loop())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
