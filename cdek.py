"""Pickup directory and optional contract quotes. No shipment creation."""
import asyncio
import gzip
import json
import math
import os
import re
import sqlite3
import time
from contextlib import closing
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as XML

import aiohttp
from aiohttp import web
import database

DIRECTORY="https://integration.cdek.ru/pvzlist.php?countryid=1&type=PVZ"
API="https://api.cdek.ru/v2/"
HEADERS={"User-Agent":"KroogVinyl/1.0 (+https://kroogvinyl.ru/offer)"}
_lock=asyncio.Lock()
_timestamp=_attempt=0
_health="idle"
_points={}
_bundle=b""


def parse(raw):
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise ValueError()
    points={}
    for _,node in XML.iterparse(BytesIO(raw)):
        if node.tag!="Pvz":
            continue
        a=node.attrib
        if (a.get("Status")=="ACTIVE" and a.get("Type")=="PVZ" and a.get("IsHandout")=="true"
                and a.get("countryCodeIso")=="RU" and a.get("ownerCode")=="CDEK"):
            try:
                lat,lon=float(a["coordY"]),float(a["coordX"])
                code=a["Code"]
                limit=node.find("WeightLimit")
                kg=float(limit.get("WeightMax","0")) if limit is not None else 0
                low=float(limit.get("WeightMin","0")) if limit is not None else 0
                if (a["City"] and a["Address"] and -85<lat<85 and -180<=lon<=180
                        and len(a["Address"])<251 and re.fullmatch(r"[A-Za-z0-9_-]{1,24}",code)
                        and math.isfinite(kg) and math.isfinite(low)):
                    points[code]=dict(code=code,city=a["City"],region=a.get("RegionName",""),
                        city_id=int(a["CityCode"]),address=a["Address"],hours=a.get("WorkTime",""),
                        reception=a.get("IsReception")=="true",cod=a.get("AllowedCod","true")!="false",
                        metro=a.get("MetroStation",""),lat=lat,lon=lon,kg=kg,low=low)
            except (KeyError,ValueError,OverflowError):
                pass
        node.clear()
    if not points:
        raise ValueError()
    data=json.dumps(list(points.values()),ensure_ascii=False,separators=(",",":")).encode()
    return points,gzip.compress(data,compresslevel=5)


async def refresh():
    global _points,_timestamp,_attempt,_bundle,_health
    async with _lock:
        now=time.time()
        if now-_timestamp<14400 or now-_attempt<120:
            return
        _attempt=now
        _health="loading"
        try:
            async with aiohttp.ClientSession(headers=HEADERS,timeout=aiohttp.ClientTimeout(total=48)) as s:
                async with s.get(DIRECTORY,allow_redirects=False) as r:
                    if r.status!=200:
                        _health=str(r.status)
                        return
                    raw=bytearray()
                    async for chunk in r.content.iter_chunked(131072):
                        raw.extend(chunk)
                        if len(raw)>80*1024*1024:
                            _health="size"
                            return
            result,packed=await asyncio.to_thread(parse,raw)
            if len(result)<100 or len({p["city_id"] for p in result.values()})<15:
                _health="partial"
                return
            _points,_bundle,_timestamp=result,packed,time.time()
            _health="ok"
        except (aiohttp.ClientError,asyncio.TimeoutError,XML.ParseError,ValueError,OSError) as exc:
            _health=type(exc).__name__
            return


def available():
    return _timestamp>time.time()-86400 and bool(_points)


async def status(request):
    if not available() and not _lock.locked():
        await refresh()
    return web.json_response({"points":len(_points) if available() else 0,
                              "state":_health,"updated":int(_timestamp)},headers={"Cache-Control":"no-store"})


def setup(db):
    db.execute("CREATE TABLE IF NOT EXISTS cdek_packages (ref INTEGER PRIMARY KEY, parcel TEXT NOT NULL)")


def boxes(quantity):
    """Estimated gross weight. Keep the last partial carton separate."""
    return [dict(weight=100+200*min(5,quantity-i),length=33,width=33,height=3)
            for i in range(0,quantity,5)]


def parcel(db,row):
    item=db.execute("SELECT parcel FROM cdek_packages WHERE ref=?",(row["id"],)).fetchone()
    if item is None and row["quantity"]==1:
        item=db.execute("SELECT parcel FROM cdek_packages WHERE ref=0").fetchone()
    if item:
        return json.loads(item[0])
    # A single-parcel quote must never use only part of a larger order.
    return boxes(row["quantity"])[0] if 1<=row["quantity"]<=5 else None


def fits(p,pack):
    if not pack:
        return True
    kg=pack["weight"]/1000
    return kg>=p["low"] and (not p["kg"] or kg<=p["kg"])


async def package(request):
    import shop
    shop.admin(request)
    data=await shop.payload(request)
    pack={k:data.get(k) for k in ("weight","length","width","height")}
    if any(type(n)!=int or not 1<=n<=(100000 if k=="weight" else 300) for k,n in pack.items()):
        raise web.HTTPBadRequest(text="Укажите вес в граммах и размеры в сантиметрах целыми числами.")
    with closing(database.get_connection()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT * FROM live_orders WHERE id=?",(request.match_info["id"],)).fetchone()
        if not row or row["cancelled"] or row["pickup"] or row["completed_at"] or row["personal_erased_at"]:
            raise web.HTTPNotFound()
        import cdek_shipping
        cdek_shipping.guard(db,row)
        refs=[row["id"]]
        if data.get("template") is True and row["quantity"]==1:
            refs.append(0)
        db.executemany("INSERT OR REPLACE INTO cdek_packages VALUES(?,?)",[(ref,json.dumps(pack)) for ref in refs])
    return web.json_response({"ok":True})


def selected(code,pack):
    point=_points.get(code) if available() and isinstance(code,str) else None
    if not point or not fits(point,pack):
        raise web.HTTPConflict(text="Обновите список СДЭК и выберите действующий пункт или введите адрес вручную.")
    return point


def rates_ready():
    import cdek_setup
    return cdek_setup.path().is_file() or bool(os.getenv("KROOG_CDEK_CLIENT") and os.getenv("KROOG_CDEK_SECRET"))


async def quote(city,pack):
    # Regular shipment (type 2), warehouse to warehouse, sender city Moscow.
    if not pack or not rates_ready():
        return None
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as s:
        async with s.post(API+"oauth/token",data=dict(grant_type="client_credentials",
                 client_id=os.environ["KROOG_CDEK_CLIENT"],client_secret=os.environ["KROOG_CDEK_SECRET"]),
                 allow_redirects=False) as r:
            if r.status!=200:
                return None
            token=(await r.json())["access_token"]
        async with s.post(API+"calculator/tarifflist",headers={"Authorization":"Bearer "+token},
                json={"type":2,"from_location":{"code":44},"to_location":{"code":city},"packages":[pack]},
                allow_redirects=False) as r:
            if r.status!=200:
                return None
            options=(await r.json()).get("tariff_codes",[])
    allowed=os.getenv("KROOG_CDEK_TARIFF","")
    choices=[v for v in options if v.get("delivery_mode")==4 and 0<float(v.get("delivery_sum") or 0)<1000000
             and (not allowed or str(v.get("tariff_code"))==allowed)]
    if not choices:
        return None
    v=min(choices,key=lambda x:float(x["delivery_sum"]))
    return dict(name=v.get("tariff_name","СДЭК"),cost=float(v["delivery_sum"]),
                days=[v.get("period_min"),v.get("period_max")])


# Shared public map tiles only. No account IDs, locations or delivery data in cache keys.
_tiles=asyncio.Semaphore(5)


def cache(path,data=None):
    filename=Path(database.DB_PATH).resolve().with_name("kroog-map-cache.sqlite")
    with closing(sqlite3.connect(filename)) as db,db:
        db.execute("CREATE TABLE IF NOT EXISTS tiles (path TEXT PRIMARY KEY, expires INTEGER, image BLOB)")
        now=int(time.time())
        if data is None:
            row=db.execute("SELECT image FROM tiles WHERE path=? AND expires>?",(path,now)).fetchone()
            return row[0] if row else None
        db.execute("DELETE FROM tiles WHERE expires<=?",(now,))
        if db.execute("SELECT count(*) FROM tiles").fetchone()[0]<3500:
            db.execute("INSERT OR REPLACE INTO tiles VALUES(?,?,?)",(path,now+7*86400,data))


async def tile(data):
    z,x,y=[data.get(k) for k in ("z","x","y")]
    if not (all(type(v)==int for v in (x,y,z)) and 5<=z<=17 and 0<=x<2**z and 0<=y<2**z):
        raise web.HTTPBadRequest()
    path=f"{z}/{x}/{y}.png"
    async with _tiles:
        raw=await asyncio.to_thread(cache,path)
        if not raw:
            async with aiohttp.ClientSession(headers={**HEADERS,"Referer":"https://kroogvinyl.ru/"},
                    timeout=aiohttp.ClientTimeout(total=5)) as s:
                async with s.get("https://tile.openstreetmap.org/"+path,allow_redirects=False) as r:
                    if r.status!=200 or r.content_type!="image/png":
                        raise web.HTTPBadGateway()
                    raw=await r.read()
                    if len(raw)>500000 or not raw.startswith(b"\x89PNG"):
                        raise web.HTTPBadGateway()
            await asyncio.to_thread(cache,path,raw)
    return web.Response(body=raw,content_type="image/png")


async def buyer(request):
    """Only public pickup data, independent of any previous paid order."""
    import shop
    data=await shop.payload(request)
    if data.get("op")=="tile":
        return await tile(data)
    if data.get("op")=="quote":
        import cdek_shipping as shipping
        uid=shop.identity(request)["id"]
        shop.limit_requests(uid,"cdek-estimate",24,60)
        if not available():
            await refresh()
        with closing(database.get_connection()) as db:
            _, totals, _=shop.order_totals(db,data,uid,request.get("limit_owner"))
            if totals["quantity"]>500:
                raise web.HTTPConflict(text="Для такого тиража доставку рассчитаем отдельно.")
            packs=boxes(totals["quantity"])
            if totals["quantity"]==1:
                template=db.execute("SELECT parcel FROM cdek_packages WHERE ref=0").fetchone()
                if template:
                    packs=[json.loads(template[0])]
            origin=shipping.office(db)
        point=shipping.check_point(data.get("code"),packs,prepaid=True)
        keys=shipping.credentials()
        rate=await shipping.calculate(keys,point,packs,totals["total"],origin)
        goods=shipping.cents(totals["total"])
        rate.update(goods=goods,token=shipping.signed([
            "checkout",uid,point["code"],totals["quantity"],goods,shipping.account(keys),rate["fee"]]))
        return web.json_response({"rate":rate})
    if data.get("op")!="points":
        raise web.HTTPBadRequest()
    shop.limit_requests(shop.identity(request)["id"],"cdek-directory",12)
    if not available():
        await refresh()
    if not available():
        raise web.HTTPServiceUnavailable()
    return web.Response(body=_bundle,content_type="application/json",headers={"Content-Encoding":"gzip"})


async def lookup(request):
    import shop
    uid=shop.identity(request)["id"]
    data=await shop.payload(request)
    with closing(database.get_connection()) as db:
        row=db.execute("""SELECT o.* FROM live_orders o JOIN shop_delivery d ON d.order_id=o.id
            WHERE o.id=? AND o.user_id=? AND (o.paid_at IS NOT NULL OR o.deferred_at IS NOT NULL) AND o.pickup=0 AND o.cancelled=0
            AND o.completed_at IS NULL AND o.personal_erased_at IS NULL""",(request.match_info["id"],uid)).fetchone()
        if not row:
            raise web.HTTPNotFound()
        import cdek_shipping as shipping
        pack=parcel(db,row)
        origin=shipping.office(db)
    if data.get("op")=="tile":
        return await tile(data)
    shop.limit_requests(uid,"cdek-lookup",35,60)
    if data.get("op")=="points":
        if not available():
            await refresh()
        if not available():
            raise web.HTTPServiceUnavailable()
        return web.Response(body=_bundle,content_type="application/json",headers={"Content-Encoding":"gzip"})
    if data.get("op")=="quote":
        import cdek_setup
        if not available():
            await refresh()
        if json.loads(row["details"]).get("cdek_fee"):
            raise web.HTTPConflict(text="Доставка СДЭК уже оплачена.")
        packs=[pack] if pack else boxes(row["quantity"])
        point=shipping.check_point(data.get("code"),packs)
        if cdek_setup.path().is_file():
            rate=await shipping.estimate(point,packs,json.loads(row["details"])["total"],origin,row)
            return web.json_response({"rate":rate})
        try:
            rate=await quote(point["city_id"],pack)
        except (ValueError,KeyError,TypeError,aiohttp.ClientError,asyncio.TimeoutError):
            rate=None
        return web.json_response({"rate":rate})
    raise web.HTTPBadRequest()


async def worker(app):
    async def loop():
        while True:
            await refresh()
            await asyncio.sleep(900)
    task=asyncio.create_task(loop())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)
