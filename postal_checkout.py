"""Russian Post checkout, parcels on demand, manager-confirmed dispatch."""
import asyncio
import hashlib
from contextvars import ContextVar
import json
import re
import time
from contextlib import closing

import aiohttp
from aiohttp import web

import cdek
import database
import finance
import postal_setup as auth

CONSENT = "postal-2026-12-18"
_cache = {}
_dispatch_account = ContextVar("post_account",default=None)


def require(ok, message="Почта вернула неполный ответ. Проверьте раздел «Отправка»."):
    if not ok:
        raise web.HTTPConflict(text=message)


def connected():
    return auth.path().is_file()


def account(keys):
    return hashlib.sha256(keys["key"].encode()).hexdigest()


async def call(method, path, body=None, params=None, pdf=False, missing=False):
    keys = auth.read()
    require(_dispatch_account.get() in (None,account(keys)),"Изменилось подключение Почты. Проверьте кабинет.")
    headers = {"Authorization":"AccessToken "+keys["token"], "X-User-Authorization":"Basic "+keys["key"],
               "Content-Type":"application/json;charset=UTF-8"}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as client:
            async with client.request(method, "https://otpravka-api.pochta.ru"+path, headers=headers,
                                      params=params, json=body, allow_redirects=False) as r:
                if missing and r.status == 404:
                    return None
                if r.status == 429:
                    raise web.HTTPTooManyRequests(text="Лимит Почты исчерпан. Повторите позже.")
                require(r.status in (200,201), f"Почта России · HTTP {r.status}. Проверьте данные и кабинет «Отправка».")
                if pdf:
                    data = await r.read()
                    require(data.startswith(b"%PDF-"))
                    return web.Response(body=data,content_type="application/pdf",headers={"Cache-Control":"no-store"})
                data = await r.json(content_type=None)
                require(isinstance(data,(list,dict)))
                return data
    except (aiohttp.ClientError, TimeoutError, ValueError):
        raise web.HTTPBadGateway(text="Нет ответа от Почты. Обновите карточку и проверьте статус.") from None


def point(row):
    if not isinstance(row,dict) or any(row.get(k) for k in ("is-private-category","is-closed","is-temporary-closed")):
        return
    code = str(row.get("postal-code"))
    kind = str(row.get("type-code","")).upper()
    if not re.fullmatch("[1-9][0-9]{5}",code) or any(k in kind for k in ("ПОЧТОМАТ","POSTAMAT","LOCKER","ПВЗ","PICKUP")):
        return
    lat,lon = row.get("latitude"),row.get("longitude")
    if not (type(lat) in (float,int) and type(lon) in (float,int) and 40<lat<85 and -180<=lon<=180):
        return
    address = row.get("address-source")
    if isinstance(address,str) and address.strip():
        return dict(code=code,lat=lat,lon=lon,address=address,city=row.get("settlement") or "",region=row.get("region") or "")


async def directory(data):
    code = data.get("code")
    if code:
        require(isinstance(code,str) and re.fullmatch("[1-9][0-9]{5}",code),"Введите индекс из шести цифр.")
        key = code
    else:
        lat,lon=data.get("lat"),data.get("lon")
        require(type(lat) in (float,int) and type(lon) in (float,int) and 40<lat<85 and -180<=lon<=180,
                "Укажите индекс отделения в России.")
        key = (round(lat,2),round(lon,2))
    if key in _cache and time.monotonic() < _cache[key][0]:
        return _cache[key][1]
    if code:
        rows = [await call("GET","/postoffice/1.0/"+code)]
    else:
        rows = await call("GET","/postoffice/1.0/nearby",params={"latitude":key[0],"longitude":key[1],
                    "top":25,"filter":"ALL","hide-private":"true","filter-by-office-type":"true"})
    result = [p for row in rows if (p:=point(row)) and (not code or p["code"]==code)]
    require(result,"Нет открытых отделений выдачи. Попробуйте соседний индекс.")
    if len(_cache)>=512:
        _cache.pop(next(iter(_cache)))
    _cache[key]=(time.monotonic()+1800,result)
    return result


def parcel(box):
    return {"mail-type":"POSTAL_PARCEL","mail-category":"ORDINARY","mass":box["weight"],
            "transport-type":"SURFACE","dimension":{k:box[k] for k in ("length","height","width")}}


async def tariff(rec):
    fee = 0
    days = []
    rates = {}
    boxes = cdek.boxes(rec["qty"])
    for box in boxes:
        if box["weight"] not in rates:
            rates[box["weight"]] = await call("POST","/1.0/tariff",{
                **parcel(box),"index-from":rec["origin"],"index-to":rec["point"],"mail-direct":643})
        rate = rates[box["weight"]]
        require(isinstance(rate,dict) and type(rate.get("total-rate")) is int and rate["total-rate"]>0
                and type(rate.get("total-vat")) is int and rate["total-vat"]>=0,"Почта не подтвердила тариф.")
        fee += rate["total-rate"]+rate["total-vat"]
        eta = rate.get("delivery-time")
        if isinstance(eta,dict) and type(eta.get("max-days")) is int and eta["max-days"]>0:
            days.append(eta["max-days"])
    return dict(cost=fee,fee=fee,insurance=0,days=max(days) if len(days)==len(boxes) else None,count=len(boxes))


async def buyer(request):
    import shop
    import ozon_delivery as vault
    uid=shop.identity(request)["id"]
    data=await shop.payload(request)
    op=data.get("op")
    if op=="tile":
        return await cdek.tile(data)
    shop.limit_requests(uid,"post-buyer",12)
    if op=="track":
        return await track(uid,data.get("ref"))
    require(connected(),"Почта временно недоступна.")
    if op=="directory":
        return web.json_response({"points":await directory(data)})
    require(op=="quote" and data.get("permission")==CONSENT,"Подтвердите передачу данных Почте России.")
    with closing(database.get_connection()) as db:
        _, totals, _=shop.order_totals(db,data,uid,request.get("limit_owner"))
    require(totals["reserved"] and 1<=totals["quantity"]<=10 and totals["total"]>0,
            "Почта доступна для заказов с резервом до 10 пластинок.")
    phone=re.sub(r"[ ()-]","",str(data.get("phone","")))
    name=" ".join(str(data.get("name","")).split())
    require(re.fullmatch(r"(?:[+]7|8)[0-9]{10}",phone) and len(name)<=100 and
            re.fullmatch(r"[а-яёА-ЯЁa-zA-Z’'-]+(?: [а-яёА-ЯЁa-zA-Z’'-]+){1,5}",name),
            "Проверьте фамилию, имя и российский номер телефона.")
    keys=auth.read()
    require(len(keys["offices"])==1,"Нужно уточнить отделение сдачи у мастерской.")
    require(data.get("point"),"Выберите отделение.")
    p=(await directory({"code":data["point"]}))[0]
    require(p["city"] and p["region"],"Нет данных о населённом пункте. Выберите другое отделение.")
    rec=dict(uid=uid,carrier="postal",client=account(keys),origin=keys["offices"][0],permission=CONSENT,
             name=name,phone="+7"+phone[-10:],address=p["address"],point=p["code"],city=p["city"],region=p["region"],
             qty=totals["quantity"],goods=finance.cents(totals["total"]))
    summary=await tariff(rec)
    rec.update(summary)
    token=vault.vault().encrypt(json.dumps(rec,ensure_ascii=False).encode()).decode()
    return web.json_response(dict(**summary,token=token,address=rec["address"],goods=rec["goods"]))


def valid(rec):
    keys=auth.read()
    return (rec.get("carrier")=="postal" and rec["permission"]==CONSENT and
            rec["origin"] in keys["offices"] and rec["client"]==account(keys))


def shipment(rec, box, num):
    surname,given,*rest=rec["name"].split()
    return {**parcel(box),"address-type-to":"DEMAND","index-to":int(rec["point"]),
            "place-to":rec["city"],"region-to":rec["region"],"postoffice-code":rec["origin"],
            "order-num":num,"mail-direct":643,"fragile":False,"recipient-name":rec["name"],
            "surname":surname,"given-name":given,"tel-address":int(rec["phone"]),
            **({"middle-name":" ".join(rest)} if rest else {})}


async def info(item):
    result=await call("GET","/1.0/shipment/"+str(item["id"]))
    require(isinstance(result,dict) and result.get("id")==item["id"] and result.get("order-num")==item["num"])
    code=str(result.get("barcode",""))
    require(re.fullmatch("[0-9]{14}",code),"Трек ещё не присвоен. Повторите проверку позже.")
    require(not item.get("number") or item["number"]==code)
    op=result.get("last-oper-type")
    attr=str(result.get("last-oper-attr",""))
    status="ready_for_shipping"
    if op=="GIVING" and attr.startswith("GIVING_RECIPIENT"):
        status="delivered"
    elif attr.startswith("GIVING_SENDER") or op=="RETURN":
        status="returned"
    elif op and op!="UNKNOWN":
        status="on_way"
    item.update(number=code,status=status,event=str(result.get("human-operation-name") or "")[:120])


def public(packages):
    return [{k:p.get(k) for k in ("number","status","event")} for p in packages if p.get("number")]


async def track(uid,ref):
    import ozon_checkout as co
    require(type(ref) is int)
    with closing(database.get_connection()) as db:
        raw=db.execute("""SELECT s.* FROM oz_shipping s JOIN live_orders o ON o.id=s.ref
          WHERE s.ref=? AND s.idem LIKE 'post-%' AND o.user_id=? AND (o.paid_at IS NOT NULL OR o.deferred_at IS NOT NULL)
          AND o.cancelled=0 AND o.completed_at IS NULL""",(ref,uid)).fetchone()
    if not raw or not raw["order_number"]:
        raise web.HTTPNotFound()
    packages=json.loads(raw["packages"])
    if ref not in co._busy and time.time()-raw["checked"]>300:
        co._busy.add(ref)
        try:
            for p in packages:
                await info(p)
            co.save_packages(ref,packages)
        finally:
            co._busy.discard(ref)
    return web.json_response({"packages":public(packages)})


async def dispatch(ref,data,raw,rec):
    """Persist each box before making a non-repeatable request."""
    token=_dispatch_account.set(rec["client"])
    try:
        return await process(ref,data,raw,rec)
    finally:
        _dispatch_account.reset(token)


async def process(ref,data,raw,rec):
    import ozon_checkout as co
    packages=json.loads(raw["packages"])
    op=data.get("op")
    require(valid(rec),"Проверьте кабинет Почты и отделение сдачи заказа.")
    if op=="label" and raw["order_number"]:
        for p in packages:
            if p["number"]==data.get("number"):
                return await call("GET",f'/1.0/forms/{p["id"]}/forms',pdf=True)
        raise web.HTTPNotFound()
    if raw["order_number"]:
        require(op in ("status","create"))
        if op=="status":
            for p in packages:
                await info(p)
            co.save_packages(ref,packages)
        return web.json_response({"ok":True})
    require(op=="create","Сначала подготовьте отправление.")
    boxes=cdek.boxes(rec["qty"])
    if not raw["cutoff"]:
        quote=await tariff(rec)
        if quote["fee"]!=rec["fee"] and data.get("accepted")!=quote["fee"]:
            return web.json_response({"changed":quote["fee"]})
        packages=[dict(num=f'KR{ref}-{raw["idem"][5:13]}-{i}',status="pending") for i in range(1,len(boxes)+1)]
        with closing(database.get_connection()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            require(db.execute("""UPDATE oz_shipping SET cutoff=?,packages=? WHERE ref=? AND cutoff IS NULL
                AND EXISTS(SELECT 1 FROM live_orders WHERE id=? AND cancelled=0 AND (paid_at IS NOT NULL OR deferred_at IS NOT NULL)
                AND completed_at IS NULL AND personal_erased_at IS NULL)""",
                (str(int(time.time())),json.dumps(packages),ref,ref)).rowcount,"Обновите карточку заказа.")
            db.execute("UPDATE finance_orders SET freight=?,revision=revision+1 WHERE ref=?",(quote["fee"],ref))
    require(len(packages)==len(boxes))
    for p,box in zip(packages,boxes):
        if "number" in p:
            continue
        if "id" not in p:
            if p.get("requested"):
                found=await call("GET","/1.0/backlog/search",params={"query":p["num"]})
                ids=[r.get("id") for r in found if isinstance(r,dict) and r.get("order-num")==p["num"]]
            else:
                p["requested"]=True
                co.save_packages(ref,packages)
                result=await call("PUT","/1.0/user/backlog",[shipment(rec,box,p["num"])])
                require(isinstance(result,dict))
                ids=result.get("result-ids") or []
                if result.get("errors") and not ids:
                    p.pop("requested")
                    co.save_packages(ref,packages)
                    if not any(item.get("id") for item in packages):
                        with closing(database.get_connection()) as db,db:
                            db.execute("UPDATE oz_shipping SET cutoff=NULL,packages='[]' WHERE ref=?",(ref,))
                    reason=str(result["errors"][0].get("error-codes",[])) if isinstance(result["errors"][0],dict) else ""
                    code=re.search(r"[A-Z][A-Z_]{4,60}",reason)
                    raise web.HTTPConflict(text="Почта отклонила заказ "+p["num"]+(" · "+code[0] if code else ""))
            require(len(ids)==1 and type(ids[0]) is int and ids[0]>0,
                    "Проверьте заказ "+p["num"]+" в «Отправке». Повторная отправка заблокирована во избежание дубля.")
            p["id"]=ids[0]
            co.save_packages(ref,packages)
        if not p.get("batch"):
            p["batch"]=True
            co.save_packages(ref,packages)
            result=await call("POST","/1.0/user/shipment",[p["id"]])
            require(isinstance(result,dict))
            if result.get("errors") and not result.get("result-ids") and not result.get("batches"):
                p.pop("batch")
                co.save_packages(ref,packages)
                raise web.HTTPConflict(text="Почта не сформировала партию. Проверьте заказ "+p["num"]+" и баланс.")
        await info(p)
        co.save_packages(ref,packages)
    with closing(database.get_connection()) as db,db:
        db.execute("UPDATE oz_shipping SET order_number=? WHERE ref=?",(", ".join(p["num"] for p in packages),ref))
    return web.json_response({"ok":True})
