"""Offline batch regression. No credentials or real shipments."""
import asyncio
import json
import os
import tempfile
from contextlib import closing
from unittest.mock import patch

from aiohttp import web
import database
import print_labels as labels
import shop


class Request(dict):
    async def json(self):
        return dict(self)


async def check():
    import pypdfium2 as pdfium
    database.init_db()
    shop.setup()
    with closing(database.get_connection()) as db,db:
        for i in range(1,4):
            info=dict(color="Белый",rpm=45,rush=i==2,contact="@tester",durations=["1:23",None])
            if i==2:
                info.update(oz_fee=350,carrier="postal")
            db.execute("""INSERT INTO shop_orders(id,user_id,request_id,color_id,quantity,details,paid_at)
                       VALUES(?,42,?,1,1,?,?)""",(i,str(i),json.dumps(info),100 if i!=3 else None))
        packs=[dict(number=n,status="ready_for_shipping" if n!="C" else "delivered") for n in "ABC"]
        db.execute("""INSERT INTO oz_shipping(ref,recipient,idem,order_number,packages)
                      VALUES(2,'mock','test','shipment',?)""",(json.dumps(packs),))
    with patch.object(shop,"is_manager",return_value=False):
        try:
            await labels.handle(Request(op="list"))
        except web.HTTPForbidden:
            pass
        else:
            raise AssertionError("Admin only")
    with patch.object(shop,"is_manager",return_value=True),patch.object(labels.ozon_checkout,"view",return_value={"name":"Тест"}):
        async def items(**kwargs):
            return json.loads((await labels.handle(Request(**kwargs))).body)["items"]
        rows=await items(op="list")
        assert [x["ref"] for x in rows]==[2,2,2,1]
        work=[x["key"] for x in rows if x["kind"]=="work"]
        ship=[x["key"] for x in rows if x["kind"]=="ship"]
        async def pdf(keys):
            data=(await labels.handle(Request(op="pdf",keys=keys))).body
            with pdfium.PdfDocument(data) as doc:
                assert len(doc)==len(keys)
                assert [round(x*25.4/72) for x in doc[0].get_size()]==[100,150]
            return data
        sample=await pdf(work[:1])
        await pdf(work[::-1])
        async def dispatch(ref,data,postal):
            assert postal and ref==2 and data["op"]=="label" and data["number"] in ("A","B")
            return web.Response(body=sample)
        with patch.object(labels.ozon_checkout,"dispatch",dispatch):
            await pdf(ship)
        assert not any(x["printed"] for x in await items(op="list"))
        marked=await items(op="mark",keys=ship,printed=True)
        assert [x["printed"] for x in marked]==[False,True,True,False]
        assert rows==await items(op="mark",keys=ship,printed=False)
        with closing(database.get_connection()) as db,db:
            db.execute("UPDATE shop_orders SET cancelled=1 WHERE id=2")
        try:
            await pdf(ship)
        except web.HTTPConflict:
            pass
        else:
            raise AssertionError("Stale batch")


def test_labels():
    with tempfile.TemporaryDirectory() as tmp,patch.object(database,"DB_PATH",os.path.join(tmp,"test.db")):
        asyncio.run(check())


if __name__=="__main__":
    test_labels()
    print("Labels OK")
