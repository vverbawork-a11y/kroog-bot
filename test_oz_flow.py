"""Offline regression for buyer pricing, payment, posting idempotency and tracking."""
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


async def run(deferred=False):
    database.init_db()
    shop.setup()
    shop.setup()
    keys=dict(client_id="sandbox",method="999",client_secret="offline")
    oz.save(keys)
    cache=gzip.compress(json.dumps({"points":[{"code":"123","address":"Тестовый пункт"}]}).encode())
    oz._directory=(("sandbox","999"),time.monotonic(),cache,True)
    async def auth(*args):
        return "mock"
    oz.authorize=auth
    await co.verify(keys)
    calls=[]
    async def query(client,endpoint,data):
        if endpoint=="delivery/check-client":
            return {"can_be_delivered":True}
        assert endpoint=="order/checkout"
        assert len(data["postings"])==2
        return dict(results=[dict(request_id=p["request_id"],posting=dict(
            estimated_delivery_cost=dict(currency_code="RUB",amount="136.50"),
            estimated_insurance_cost=dict(currency_code="RUB",amount="36"),
            estimated_delivery_days=7)) for p in data["postings"]])
    oz.query=query
    async def call(client,endpoint,data,idem=None):
        calls.append((endpoint,idem))
        if endpoint=="order/create":
            assert idem and data["recipient"]["full_name"]=="Иван Иванов"
            if len(calls)==1:
                raise TimeoutError()
            return dict(order_number="TEST",postings=[dict(request_id=p["request_id"],posting_number=str(i)) for i,p in enumerate(data["postings"])])
        if endpoint=="posting/approve":return {}
        if endpoint=="posting/info":
            return dict(postings=[dict(posting_number=n,status="ready_for_shipping") for n in data["posting_numbers"]])
        assert endpoint=="posting/label"
        return web.Response(body=b"%PDF-test")
    co.call=call
    data=dict(color=1,quantity=6,label=False,sleeve=False,rush=False,contact="tester",
              consent_version=shop.CONSENT_VERSION,request_id=str(uuid.uuid4()))
    result=await co.buyer(Req(dict(data,op="quote",name="Иван Иванов",phone="+70000000000",point="123",permission=co._consent)))
    rate=json.loads(result.body)
    assert rate["fee"]==34500 and rate["days"]==7
    data.update(oz_quote=rate["token"],carrier="ozon",expected_total=(rate["goods"]+rate["fee"])/100)
    for altered,uid in [(dict(data,quantity=5),42),(data,77),(dict(data,expected_total=1),42),(dict(data,oz_quote="bad"),42)]:
        try:await shop.place(Req(altered,uid))
        except web.HTTPConflict:pass
        else:raise AssertionError("tamper")
    ref=json.loads((await shop.place(Req(data))).body)["id"]
    assert json.loads((await shop.place(Req(data))).body)["id"]==ref
    try:await co.dispatch(ref,{"op":"create"})
    except web.HTTPConflict:pass
    else:raise AssertionError("unpaid")
    with closing(database.get_connection()) as db,db:
        row=db.execute("SELECT * FROM live_orders WHERE id=?",(ref,)).fetchone()
        assert "Иван" not in row["details"]
        if deferred:
            db.commit()
            await shop.defer_payment(Req(dict(total=data["expected_total"]),uid=1,ref=ref))
        else:
            shop.apply_payment(db,row)
        assert not db.execute("SELECT * FROM shop_delivery").fetchone()
        assert db.execute("SELECT shipping FROM finance_orders WHERE ref=?",(ref,)).fetchone()[0]==34500
        inv=robopay.insert(db,ref,finance.cents(data["expected_total"]),int(time.time())+600)
        receipt=json.loads(unquote(robopay.params(inv,34500)["Receipt"]))
        assert sum(i["sum"] for i in receipt["items"])==data["expected_total"]
        if not deferred:
            profiles.record(db,row,"production")
    try:await co.dispatch(ref,{"op":"create"})
    except web.HTTPConflict:pass
    else:raise AssertionError("timeout")
    await co.dispatch(ref,{"op":"create"})
    await co.dispatch(ref,{"op":"create"})
    assert calls[0]==calls[1] and len(calls)==4
    await co.dispatch(ref,{"op":"status"})
    assert (await co.dispatch(ref,{"op":"label","number":"1"})).body.startswith(b"%PDF")
    try:await co.track(33,{"ref":ref})
    except web.HTTPNotFound:pass
    else:raise AssertionError("privacy")
    assert len(json.loads((await co.track(42,{"ref":ref})).body)["packages"])==2
    if deferred:
        with closing(database.get_connection()) as db,db:
            row=db.execute("SELECT * FROM live_orders WHERE id=?",(ref,)).fetchone()
            assert row["paid_at"] is None and row["deferred_at"] and row["indefinite"]
            assert not db.execute("SELECT * FROM fiscal_receipts").fetchone()
            assert profiles.stage(db,row)=="production"
            shop.apply_payment(db,row)
            assert profiles.stage(db,row)=="production"
    assert website.PUBLIC["POST"].fullmatch("/api/ozon/buyer")
    assert website.MANAGER["POST"].fullmatch("/api/orders/1/ozon")
    assert not website.PUBLIC["POST"].fullmatch("/api/orders/1/ozon")
    with closing(database.get_connection()) as db,db:
        db.execute("UPDATE shop_orders SET completed_at=? WHERE id=?",(int(time.time())-31*86400,ref))
    shop.sweep_privacy()
    with closing(database.get_connection()) as db:
        assert not co.record(db,ref)
        assert db.execute("SELECT shipping FROM finance_orders WHERE ref=?",(ref,)).fetchone()[0]==34500
    print("Ozon offline flow OK")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp, patch.object(database,"DB_PATH",str(Path(tmp)/"test.db")), patch.object(config,"ADMIN_ID",1),patch.dict(os.environ,{"KROOG_WEB_SECRET":"x"*64}):
        with patch.object(shop,"identity",lambda r:{"id":r["uid"]}):
            asyncio.run(run())
            database.DB_PATH=str(Path(tmp)/"deferred.db")
            asyncio.run(run(True))
