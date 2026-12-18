"""Ozon credentials, directory, quotes and owner diagnostics."""
import asyncio
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import cdek
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import tempfile
from uuid import UUID

import aiohttp
from aiohttp import web
from yarl import URL
import database

TOKEN = URL("https://xapi.ozon.ru/oauth/token")
SCOPES = ["delivery-api.delivery", "delivery-api.delivery-point", "delivery-api.order"]


def vault():
    from cryptography.fernet import Fernet
    secret = os.environ.get("KROOG_WEB_SECRET", "").encode()
    if len(secret) < 32:
        raise web.HTTPServiceUnavailable()
    key = hmac.digest(secret, b"kroog/ozon-delivery/private-app/v1", hashlib.sha256)
    return Fernet(base64.urlsafe_b64encode(key))


def path():
    return Path(database.DB_PATH).resolve().with_name(".kroog-ozon.enc")


def save(keys):
    target = path()
    data = vault().encrypt(json.dumps(keys).encode())
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, target)
        finally:
            Path(f.name).unlink(missing_ok=True)


def read():
    from cryptography.fernet import InvalidToken
    try:
        return json.loads(vault().decrypt(path().read_bytes()))
    except (InvalidToken, OSError, ValueError):
        raise web.HTTPConflict(text="Введите ключи приложения заново.") from None


async def authorize(keys, required=SCOPES):
    payload = dict(client_id=keys["client_id"], client_secret=keys["client_secret"], grant_type="client_credentials", scope=required)
    try:
        async with asyncio.timeout(12), aiohttp.ClientSession() as session:
            url = TOKEN
            for _ in range(4):
                async with session.post(url, json=payload, allow_redirects=False) as r:
                    if r.status in (301,302,303,307,308):
                        url = url.join(URL(r.headers["Location"]))
                        if url.origin()!=TOKEN.origin() or url.user or url.password or url.path!=TOKEN.path:
                            raise ValueError()
                        continue
                    if r.status in (400,401,403):
                        raise web.HTTPConflict(text="Ozon не подтвердил доступ. Проверьте ключи и права приложения.")
                    if r.status != 200:
                        raise ValueError()
                    data = await r.json(content_type=None)
                    if not isinstance(data,dict) or not data.get("access_token"):
                        raise ValueError()
                    scopes = data.get("scope",[])
                    if isinstance(scopes,str):
                        scopes=scopes.split()
                    if not isinstance(scopes,list) or not all(k in scopes for k in required):
                        raise web.HTTPConflict(text="Проверьте права на доставку, пункты выдачи и заказы.")
                    return data["access_token"]
    except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError):
        pass
    raise web.HTTPBadGateway()


async def setup_app(request):
    import shop
    if not shop.is_manager(request):
        raise web.HTTPNotFound()
    data = await shop.payload(request)
    op = data.get("op")
    if op=="tile":
        return await cdek.tile(data)
    if op=="directory":
        shop.limit_requests(shop.identity(request)["id"],"oz-directory",12)
        return directory(data)
    import ozon_checkout
    if op == "status":
        if path().is_file():
            return web.json_response({"saved":True, "method":read().get("method",""),"posting":ozon_checkout.ready()})
        return web.json_response({"saved":False})
    if op in ("points","quote"):
        shop.limit_requests(shop.identity(request)["id"], "ozon-quote", 12)
        return web.json_response(await preview(op, data))
    shop.limit_requests(shop.identity(request)["id"], "ozon-setup", 6)
    if op == "disconnect":
        if enabled_orders():
            raise web.HTTPConflict(text="Сначала завершите действующие заказы Ozon.")
        path().unlink(missing_ok=True)
        return web.json_response({"saved":False})
    if op == "connect":
        cid, secret = data.get("client_id"), data.get("client_secret")
        if not (isinstance(cid,str) and isinstance(secret,str) and 1<=len(secret)<=2048):
            raise web.HTTPBadRequest(text="Нужны оба ключа приложения.")
        try:
            keys = dict(client_id=str(UUID(cid)),client_secret=secret)
        except ValueError:
            raise web.HTTPBadRequest(text="Проверьте Client ID приложения Ozon Доставки.")
    elif op == "check":
        keys = read()
    else:
        raise web.HTTPBadRequest()
    await authorize(keys)
    if op == "connect":
        if path().is_file():
            old = read()
            if old["client_id"]==keys["client_id"] and old.get("method"):
                keys["method"]=old["method"]
            elif enabled_orders():
                raise web.HTTPConflict(text="Нельзя сменить кабинет при активных заказах Ozon.")
        save(keys)
    if keys.get("method"):
        posting=await ozon_checkout.verify(keys)
        return web.json_response({"saved":True,"verified":True,"posting":posting,"method":keys["method"]})
    return web.json_response({"saved":True, "verified":True})


def enabled_orders():
    from contextlib import closing
    with closing(database.get_connection()) as db:
        return bool(db.execute("""SELECT 1 FROM oz_shipping s JOIN live_orders o ON o.id=s.ref
            WHERE o.cancelled=0 AND o.completed_at IS NULL LIMIT 1""").fetchone())


def identifier(value):
    if not re.fullmatch(r"[1-9][0-9]{0,18}",str(value)) or int(value)>=2**63:
        raise web.HTTPBadRequest(text="Проверьте числовой ID метода и пункта выдачи.")
    return int(value)


async def query(session, endpoint, payload):
    if endpoint not in ("delivery-point/list","delivery-point/info","delivery/check-client","order/checkout"):
        raise ValueError()
    url = URL("https://api-delivery.ozon.ru/v1/"+endpoint)
    for _ in range(4):
        async with session.post(url,json=payload,allow_redirects=False) as r:
            if r.status in (301,302,303,307,308):
                redirect = url.join(URL(r.headers["Location"]))
                if redirect.origin()!=url.origin() or redirect.user or redirect.password or redirect.path!=url.path:
                    raise ValueError()
                url=redirect
                continue
            if r.status!=200:
                raise web.HTTPConflict(text=f"Ozon · {endpoint} · HTTP {r.status}. Проверьте права приложения и параметры расчёта.")
            data=await r.json(content_type=None)
            if not isinstance(data,dict):
                raise ValueError()
            return data
    raise ValueError()


async def sample(session, method):
    page={"limit":100}
    for _ in range(3):
        data=await query(session,"delivery-point/list",{"pagination":page})
        ids=[]
        for row in data["delivery_points"]:
            methods=row.get("shipment_method_ids",[])
            if str(method) in map(str,methods if isinstance(methods,list) else [methods]):
                ids.append(identifier(row["delivery_point_id"]))
        if ids:
            info=await query(session,"delivery-point/info",{"delivery_point_ids":ids})
            points=[dict(id=str(p["delivery_point_id"]),address=p["full_address"])
                    for p in info["delivery_points"] if p.get("is_active") and p.get("full_address")
                    and int(p["delivery_point_id"]) in ids]
            if points:
                return {"points":points}
        if not data.get("next_cursor"):
            break
        page["cursor"]=data["next_cursor"]
    raise web.HTTPConflict(text="В первой выборке Ozon нет ПВЗ для этого метода. Проверьте его ID и статус в Ozon.")


def price(value):
    amount=value["amount"]
    if value["currency_code"]!="RUB" or not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2}0*)?",str(amount)):
        raise ValueError()
    return f"{Decimal(str(amount)):.2f}"


async def estimate(session,method,data):
    point=identifier(data.get("point"))
    phone=re.sub(r"[ ()-]","",str(data.get("phone","")))
    if not re.fullmatch(r"(?:\+7|8)[0-9]{10}",phone):
        raise web.HTTPBadRequest(text="Укажите свой телефон Ozon в формате +7 и 10 цифр.")
    qty=data.get("qty")
    amount=str(data.get("amount","")).replace(",",".")
    if type(qty)!=int or not 1<=qty<=5 or not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,2})?",amount) or Decimal(amount)<=0:
        raise web.HTTPBadRequest(text="Укажите от 1 до 5 пластинок и стоимость всей посылки в рублях.")
    recipient={"phone_number":"+7"+phone[-10:]}
    if (await query(session,"delivery/check-client",recipient)).get("can_be_delivered") is not True:
        raise web.HTTPConflict(text="Ozon не подтвердил доступность доставки по этому номеру.")
    box=cdek.boxes(qty)[0]
    cutoff=(datetime.now(timezone.utc)+timedelta(days=1)).replace(hour=9,minute=0,second=0,microsecond=0)
    posting=dict(request_id=101,shipment_method_id=method,cutoff_at=cutoff.strftime("%Y-%m-%dT%H:%M:%SZ"),
                 declared_value=dict(amount=f"{Decimal(amount):.2f}",currency_code="RUB"),
                 dimensions=dict(weight_g=box["weight"], **{k+"_mm":box[k]*10 for k in ("length","width","height")}))
    result=await query(session,"order/checkout",dict(recipient=recipient,postings=[posting],
                        delivery={"delivery_point":{"delivery_point_id":point}}))
    row,=result["results"]
    if str(row["request_id"])!="101" or row.get("error"):
        raise web.HTTPConflict(text="Ozon не подтвердил расчёт. Проверьте метод отгрузки, страховку и выбранный ПВЗ.")
    p=row["posting"]
    return dict(delivery=price(p["estimated_delivery_cost"]),insurance=price(p["estimated_insurance_cost"]),
                days=int(p["estimated_delivery_days"]))


async def preview(op,data):
    method=identifier(data.get("method"))
    keys=read()
    try:
        async with asyncio.timeout(17):
            token=await authorize(keys)
            async with aiohttp.ClientSession(headers={"Authorization":"Bearer "+token}) as session:
                if op=="points":
                    return await sample(session,method)
                result=await estimate(session,method,data)
        if read()!=keys:
            raise web.HTTPConflict(text="Подключение изменилось. Повторите расчёт.")
        save(dict(keys,method=str(method)))
        return result
    except (aiohttp.ClientError,TimeoutError,KeyError,ValueError,TypeError,AttributeError,ArithmeticError):
        raise web.HTTPConflict(text="Не удалось получить полный ответ Ozon. Повторите проверку позже.") from None


def map_point(p):
    coords=p.get("coordinates") or {}
    try:
        lat,lon=float(coords["latitude"]),float(coords["longitude"])
        code=str(identifier(p["delivery_point_id"]))
    except (KeyError,ValueError,TypeError,web.HTTPBadRequest):
        return None
    address=p.get("full_address")
    if p.get("is_active") and isinstance(address,str) and address and -85<lat<85 and -180<=lon<=180:
        return dict(code=code,city="",address=address,lat=lat,lon=lon)


async def batch(session,endpoint,payload):
    for attempt in range(4):
        try:
            return await query(session,endpoint,payload)
        except (aiohttp.ClientError,TimeoutError,web.HTTPConflict) as exc:
            if attempt==3 or (isinstance(exc,web.HTTPConflict) and any(f"HTTP {n}" in exc.text for n in (400,401,403,404))):
                raise
            await asyncio.sleep(2**(attempt+1))


async def collect(session,method,pause=0.16,progress=None):
    page={"limit":100}
    seen=set()
    points={}
    for _ in range(2500):
        data=await batch(session,"delivery-point/list",dict(pagination=page.copy()))
        ids=set()
        for row in data["delivery_points"]:
            methods=row.get("shipment_method_ids",[])
            if method in map(str,methods if isinstance(methods,list) else [methods]):
                ids.add(identifier(row["delivery_point_id"]))
        if ids:
            await asyncio.sleep(pause)
            info=await batch(session,"delivery-point/info",{"delivery_point_ids":sorted(ids)})
            if progress and not points and info.get("delivery_points"):
                first=info["delivery_points"][0]
                _stats["coordinates"]=bool(first.get("coordinates"))
                _stats["active"]=bool(first.get("is_active"))
            for row in info["delivery_points"]:
                item=map_point(row)
                if item and int(item["code"]) in ids:
                    points[item["code"]]=item
        if progress and points:
            await progress(points)
        cursor=data.get("next_cursor")
        if not cursor:
            if not points:
                raise ValueError()
            return list(points.values())
        if cursor in seen:
            raise ValueError()
        seen.add(cursor)
        page["cursor"]=cursor
        await asyncio.sleep(pause)
    raise ValueError()


def directory(data):
    keys=read()
    method=keys.get("method")
    if not method or data.get("method")!=method:
        raise web.HTTPConflict(text="Сначала сохраните метод расчётом на тестовом ПВЗ.")
    cache=_directory
    if not cache or cache[0]!=(keys["client_id"],method) or asyncio.get_running_loop().time()-cache[1]>86400:
        return web.json_response({"loading":True,"points":[]})
    return web.Response(body=cache[2],content_type="application/json",headers={"Content-Encoding":"gzip"})


_directory=None
_stats={"count":0,"phase":"idle"}


def health():
    return dict(_stats)


async def worker(app):
    import gzip
    import logging
    import time
    async def loop():
        global _directory
        loop=asyncio.get_running_loop()
        retry=0
        while True:
            try:
                keys=read() if path().is_file() else {}
                if not keys.get("method"):
                    _directory=None
                    _stats.update(count=0,phase="idle")
                else:
                    tag=(keys["client_id"],keys["method"])
                    digest=hashlib.sha256(repr(tag).encode()).hexdigest()
                    target=path().with_name(".oz-pvz-"+digest+".gz")
                    if not _directory or _directory[0]!=tag:
                        _directory=None
                        _stats.update(count=0,phase="loading")
                        if target.exists() and 0<=time.time()-target.stat().st_mtime<86400:
                            def restore():
                                blob=target.read_bytes()
                                return blob,len(json.loads(gzip.decompress(blob))["points"])
                            try:
                                blob,n=await asyncio.to_thread(restore)
                                _directory=(tag,loop.time()-(time.time()-target.stat().st_mtime),blob,True)
                                _stats.update(count=n,phase="ready")
                            except (OSError,ValueError,KeyError,EOFError):
                                pass
                    if not _directory or not _directory[3] or loop.time()-_directory[1]>21600:
                        _stats.update(phase="loading")
                        token=await authorize(keys)
                        last=0
                        async def publish(items,complete=False):
                            global _directory
                            nonlocal last
                            if not complete and (loop.time()-last<15 or (_directory and _directory[3] and loop.time()-_directory[1]<86400)):
                                return
                            rows=list(items) if complete else list(items.values())
                            def encode():
                                raw=json.dumps(dict(points=rows,loading=not complete),ensure_ascii=False,separators=(",",":")).encode()
                                return gzip.compress(raw,3)
                            body=await asyncio.to_thread(encode)
                            if read()!=keys:
                                raise ValueError()
                            last=loop.time()
                            _directory=(tag,last,body,complete)
                            _stats.update(count=len(rows),phase="ready" if complete else "loading")
                            if complete:
                                def persist():
                                    tmp=target.with_suffix(".tmp")
                                    tmp.write_bytes(body)
                                    os.replace(tmp,target)
                                await asyncio.to_thread(persist)
                        async with asyncio.timeout(1500),aiohttp.ClientSession(
                            headers={"Authorization":"Bearer "+token},timeout=aiohttp.ClientTimeout(total=25)) as session:
                            points=await collect(session,tag[1],progress=publish)
                        await publish(points,True)
                        del points
                retry=0
            except Exception as exc:
                code=re.search(r"HTTP (\d{3})",exc.text or "") if isinstance(exc,web.HTTPConflict) else None
                stage="info_" if code and "delivery-point/info" in exc.text else "list_" if code else ""
                _stats.update(phase="retry_"+stage+(code[1] if code else type(exc).__name__))
                logging.getLogger(__name__).warning("Ozon directory refresh: %s",type(exc).__name__)
                retry=min(5,retry+1)
            await asyncio.sleep(20 if not retry else 15*2**retry)
    task=asyncio.create_task(loop())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)
