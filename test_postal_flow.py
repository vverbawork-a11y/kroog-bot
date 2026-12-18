"""Offline regression for buyer pricing, payment, postal dispatch recovery and tracking."""
import asyncio, json, os, gzip, time, uuid, tempfile
from pathlib import Path
from unittest.mock import patch
from contextlib import closing
from urllib.parse import unquote
from aiohttp import web
import database, shop, config, ozon_checkout as co, ozon_delivery as oz, profiles, robopay, finance, website


class Req(dict):
    content_type="application/json"
    method="POST"
    query={}
    def __init__(self,data,uid=42,ref=None):
        super().__init__(uid=uid)
        self.data=data
        self.match_info={"id":str(ref)} if ref else {}
    async def json(self):
        return self.data


async def run():
    database.init_db()
    shop.setup()
    shop.setup()
    import postal_checkout as post
    post.auth.save({"key":"dummy","token":"dummy","offices":["101000"]})
    created={}
    batches=[]
    delivered=False
    price=40000
    async def call(method,path,body=None,params=None,pdf=False,**kw):
        if path.startswith("/postoffice/"):
            row={"postal-code":"352900","latitude":45,"longitude":41,"address-source":"Тест","region":"Край","settlement":"Армавир"}
            return [row,dict(row,**{"is-closed":True})] if params else row
        if path=="/1.0/tariff":
            assert body["mass"] in (300,1100)
            return {"total-rate":price,"total-vat":10000,"delivery-time":{"max-days":5}}
        if method=="PUT":
            n=body[0]["order-num"]
            assert n not in created and body[0]["address-type-to"]=="DEMAND"
            created[n]=dict(id=len(created)+1,**{"order-num":n})
            if len(created)==1:raise web.HTTPBadGateway()
            return {"result-ids":[created[n]["id"]]}
        if path=="/1.0/backlog/search":return [created[params["query"]]]
        if method=="POST":
            assert body[0] not in batches
            batches.extend(body)
            return {"result-ids":body}
        if pdf:return web.Response(body=b"%PDF-test")
        obj=list(created.values())[int(path.split("/")[-1])-1]
        return dict(obj,barcode=str(10000000000000+obj["id"]),**({"last-oper-type":"GIVING","last-oper-attr":"GIVING_RECIPIENT"} if delivered else {}))
    post.call=call
    assert len(await post.directory({"lat":45,"lon":41}))==1
    data=dict(color=1,quantity=6,label=False,sleeve=False,rush=False,contact="tester",
              consent_version=shop.CONSENT_VERSION,request_id=str(uuid.uuid4()))
    result=await post.buyer(Req(dict(data,op="quote",name="Иван Иванов",phone="+70000000000",point="352900",permission=post.CONSENT)))
    rate=json.loads(result.body)
    assert rate["fee"]==100000 and rate["days"]==5
    data.update(oz_quote=rate["token"],carrier="postal",expected_total=(rate["goods"]+rate["fee"])/100)
    for altered,uid in [(dict(data,carrier="ozon"),42),(dict(data,quantity=5),42),(data,77),(dict(data,expected_total=1),42),(dict(data,oz_quote="bad"),42)]:
        try:await shop.place(Req(altered,uid))
        except web.HTTPConflict:pass
        else:raise AssertionError("tamper")
    ref=json.loads((await shop.place(Req(data))).body)["id"]
    assert json.loads((await shop.place(Req(data))).body)["id"]==ref
    try:await co.dispatch(ref,{"op":"create"},True)
    except web.HTTPConflict:pass
    else:raise AssertionError("unpaid")
    with closing(database.get_connection()) as db,db:
        row=db.execute("SELECT * FROM live_orders WHERE id=?",(ref,)).fetchone()
        assert "Иван" not in row["details"]
        shop.apply_payment(db,row)
        assert not db.execute("SELECT * FROM shop_delivery").fetchone()
        assert db.execute("SELECT shipping FROM finance_orders WHERE ref=?",(ref,)).fetchone()[0]==100000
        inv=robopay.insert(db,ref,finance.cents(data["expected_total"]),int(time.time())+600)
        receipt=json.loads(unquote(robopay.params(inv,100000,"postal")["Receipt"]))
        assert "Почтой России" in receipt["items"][-1]["name"]
        assert sum(i["sum"] for i in receipt["items"])==data["expected_total"]
        profiles.record(db,row,"production")
    price+=100
    assert json.loads((await co.dispatch(ref,{"op":"create"},True)).body)["changed"]==100200 and not created
    try:await co.dispatch(ref,{"op":"create","accepted":100200},True)
    except web.HTTPBadGateway:pass
    else:raise AssertionError("timeout")
    for _ in range(2):await co.dispatch(ref,{"op":"create"},True)
    assert len(created)==2 and len(batches)==2
    assert (await co.dispatch(ref,{"op":"label","number":"10000000000001"},True)).body.startswith(b"%PDF")
    try:await post.track(33,ref)
    except web.HTTPNotFound:pass
    else:raise AssertionError("privacy")
    delivered=True
    await co.dispatch(ref,{"op":"status"},True)
    tracks=json.loads((await post.track(42,ref)).body)["packages"]
    assert len(tracks)==2 and all(p["status"]=="delivered" and "id" not in p for p in tracks)
    try:await co.track(42,{"ref":ref})
    except web.HTTPNotFound:pass
    else:raise AssertionError("carrier")
    assert website.PUBLIC["POST"].fullmatch("/api/postal/buyer")
    assert website.MANAGER["POST"].fullmatch("/api/orders/1/postal")
    assert not website.PUBLIC["POST"].fullmatch("/api/orders/1/postal")
    with closing(database.get_connection()) as db,db:
        db.execute("UPDATE shop_orders SET completed_at=? WHERE id=?",(int(time.time())-31*86400,ref))
    shop.sweep_privacy()
    with closing(database.get_connection()) as db:
        assert not co.record(db,ref)
        assert db.execute("SELECT shipping FROM finance_orders WHERE ref=?",(ref,)).fetchone()[0]==100000
    print("Postal offline flow OK")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp, patch.object(database,"DB_PATH",str(Path(tmp)/"test.db")), patch.object(config,"ADMIN_ID",1),patch.dict(os.environ,{"KROOG_WEB_SECRET":"x"*64}):
        with patch.object(shop,"identity",lambda r:{"id":r["uid"]}):
            asyncio.run(run())
