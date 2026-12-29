"""Authenticated print batches. No posting, payment or inventory mutations."""
import asyncio
import base64
import hashlib
import json
import time
from contextlib import closing

from aiohttp import web
import database
import numbering
import ozon_checkout
import cdek_shipping

_batch = asyncio.Lock()


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS label_prints(
        ref INTEGER NOT NULL, kind TEXT NOT NULL, stamp TEXT NOT NULL,
        printed INTEGER NOT NULL, PRIMARY KEY(ref,kind,stamp))""")


def key(ref, kind, number=""):
    stamp = hashlib.sha256(f"{ref}/{kind}/{number}".encode()).hexdigest()[:24]
    return f"{ref}-{kind}-{stamp}"


def queue(db,production=None):
    import shop
    marks = {f"{r[0]}-{r[1]}-{r[2]}" for r in db.execute("SELECT ref,kind,stamp FROM label_prints")}
    items = []
    for row in (shop.production_queue(db) if production is None else production):
        ref = row["id"]
        def add(kind, number=""):
            token = key(ref,kind,number)
            items.append(dict(key=token, ref=ref, kind=kind, printed=token in marks,
                              carrier=row["carrier"], number=number, rush=row["rush"],
                              color=row["color"], quantity=row["quantity"]))
        add("work")
        if row["carrier"]=="cdek":
            cs=cdek_shipping.record(db,ref)
            if cs and cs["track"]:
                add("ship",cs["track"])
                items[-1]["places"]=cs["places"]
            continue
        if row["carrier"] not in ("ozon","postal"):
            continue
        shipping = ozon_checkout.record(db,ref)
        if shipping and shipping["order_number"]:
            for p in json.loads(shipping["packages"]):
                if p.get("number") and p["status"]=="ready_for_shipping":
                    add("ship",str(p["number"]))
    return items


def select(db, keys):
    if (not isinstance(keys,list) or not keys or not all(isinstance(k,str) for k in keys)
            or len(keys)!=len(set(keys))):
        raise web.HTTPBadRequest(text="Выберите этикетки.")
    wanted=set(keys)
    rows=[r for r in queue(db) if r["key"] in wanted]
    if len(rows)!=len(keys) or len({r["kind"] for r in rows})!=1:
        raise web.HTTPConflict(text="Состав очереди изменился. Обновите список этикеток.")
    return rows


def work_data(db, ref):
    r=db.execute("""SELECT o.details,o.display_no,p.name,d.fields FROM live_orders o
        LEFT JOIN customer_profiles p ON p.user_id=o.user_id
        LEFT JOIN shop_delivery d ON d.order_id=o.id WHERE o.id=?""",(ref,)).fetchone()
    data=json.loads(r["details"])
    name=r["name"] or data.get("buyer_name")
    if not name and r["fields"]:
        name=json.loads(r["fields"]).get("name")
    if not name and data.get("oz_fee"):
        shipping=ozon_checkout.view(db,ref,True)
        name=shipping and shipping["name"]
    contact=data.get("contact") or ""
    return dict(display=numbering.code(ref), buyer=name or (contact if contact.startswith("@") else "Заказ с сайта"),
                rpm=data.get("rpm",33), durations=data.get("durations") or [],
                label=data.get("label"),sleeve=data.get("sleeve"))


async def label(item):
    ref=item["ref"]
    if item["carrier"]=="cdek":
        return await cdek_shipping.document(ref,item["number"])
    if ref in ozon_checkout._busy:
        raise web.HTTPConflict(text="Обновляется отправление. Попробуйте через минуту.")
    ozon_checkout._busy.add(ref)
    try:
        # Only the read-only PDF operation can be issued here.
        response=await ozon_checkout.dispatch(ref,{"op":"label","number":item["number"]},item["carrier"]=="postal")
        return response.body
    finally:
        ozon_checkout._busy.discard(ref)


async def handle(request):
    import shop
    shop.admin(request)
    data=await shop.payload(request)
    op=data.get("op")
    with closing(database.get_connection()) as db,db:
        if op=="list":
            return web.json_response({"items":queue(db)})
        if op=="mark":
            db.execute("BEGIN IMMEDIATE")
        rows=select(db,data.get("keys"))
        if op=="mark" and type(data.get("printed")) is bool:
            for item in rows:
                values=(item["ref"],item["kind"],item["key"].split("-")[-1])
                if data["printed"]:
                    db.execute("INSERT OR REPLACE INTO label_prints VALUES(?,?,?,?)",(*values,int(time.time())))
                else:
                    db.execute("DELETE FROM label_prints WHERE ref=? AND kind=? AND stamp=?",values)
            return web.json_response({"items":queue(db)})
        if op!="pdf":
            raise web.HTTPBadRequest()
        kind=rows[0]["kind"]
        if kind=="work":
            for item in rows:
                item.update(work_data(db,item["ref"]))
    if _batch.locked():
        raise web.HTTPConflict(text="Уже готовится PDF. Дождитесь окончания.")
    async with _batch:
        if kind=="ship":
            async def fetch(group):
                # Multiple packages of a single order share the posting lock.
                for item in group:
                    try:
                        item["pdf"]=await label(item)
                    except web.HTTPException as e:
                        raise web.HTTPConflict(text=f'Ярлык {item["number"]} · {e.text}') from None
            groups={}
            for item in rows:
                groups.setdefault(item["ref"],[]).append(item)
            jobs=list(groups.values())
            for i in range(0,len(jobs),3):
                results=await asyncio.gather(*(fetch(g) for g in jobs[i:i+3]),return_exceptions=True)
                for result in results:
                    if isinstance(result,BaseException):
                        raise result
            for item in rows:
                item["pdf"]=base64.b64encode(item["pdf"]).decode("ascii")
        with closing(database.get_connection()) as db:
            select(db,data["keys"])
    return web.json_response({"items":rows},headers={"Cache-Control":"private, no-store"})
