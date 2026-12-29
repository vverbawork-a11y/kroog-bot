"""CDEK lifecycle with a real test web shop and a stub carrier. No external writes."""
import base64
from contextlib import closing
from urllib.parse import unquote
import database
import robopay
import json
import time
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from aiohttp import web
import cdek
import cdek_setup
import cdek_shipping as shipping
import profiles
import shop
import test_cdek
import test_website


class Checkout(unittest.IsolatedAsyncioTestCase):
    asyncTearDown=test_website.BrowserTests.asyncTearDown
    headers=test_website.BrowserTests.headers
    params=test_website.BrowserTests.params
    open_shop=test_website.BrowserTests.open_shop
    verify=test_website.BrowserTests.verify

    async def asyncSetUp(self):
        await test_website.BrowserTests.asyncSetUp(self)
        self.enterContext(patch.dict("os.environ",KROOG_WEB_SECRET="x"*64,KROOG_CDEK_TARIFF=""))
        self.keys=dict(client_id="sample",client_secret="sample-only")
        cdek_setup.save(self.keys)
        points,_=cdek.parse(test_cdek.XML.replace(b'IsHandout=',b'IsReception="true" IsHandout='))
        self.assertTrue(points["T1"]["reception"])
        points["T2"]=dict(points["T1"],code="T2",address="Test 2",city_id=137)
        self.enterContext(patch.multiple(cdek,_points=points,_timestamp=time.time()))
        self.enterContext(patch.object(shipping,"call",side_effect=self.carrier))
        self.uuid,self.job=str(uuid4()),str(uuid4())
        self.price=250
        self.posted=[]
        self.track="1234567890"
        self.status="CREATED"
        self.timeout=False
        self.admin=self.headers(42)
        self.user=self.headers(43)
        self.path="/api/orders/1/cdek"

    async def carrier(self, keys, path, body=None, params=None, pdf=False):
        self.assertEqual(keys,self.keys)
        if path.startswith("calculator/"):
            self.assertEqual(body["type"],1)
            self.assertNotIn("recipient",body)
            self.assertEqual(body["delivery_point"],"T2")
            if path=="calculator/tarifflist":
                return dict(tariff_codes=[dict(delivery_mode=1,delivery_sum=1,tariff_code=136),
                                         dict(delivery_mode=4,delivery_sum=5,tariff_code=999),
                                         dict(delivery_mode=4,delivery_sum=230,tariff_code=136)])
            self.assertEqual(path,"calculator/tariff")
            self.assertEqual(body["tariff_code"],136)
            return dict(total_sum=self.price,period_min=2,period_max=4)
        if path=="orders" and body:
            self.posted.append(body)
            if self.timeout:
                raise web.HTTPBadGateway()
            return dict(entity=dict(uuid=self.uuid),requests=[dict(type="CREATE",state="ACCEPTED")])
        if path in ("orders","orders/"+self.uuid):
            im=self.posted[0]["number"]
            if path=="orders":
                self.assertEqual(params,{"im_number":im})
            return dict(entity=dict(uuid=self.uuid,number=im,cdek_number=self.track,statuses=[dict(code=self.status)]))
        if path in ("print/barcodes","print/orders"):
            self.assertEqual(body["orders"],[dict(order_uuid=self.uuid)])
            if path.endswith("barcodes"):
                self.assertEqual(body["format"],"A6")
            return dict(entity=dict(uuid=self.job))
        if path.endswith(self.job):
            return dict(entity=dict(url="https://unused.invalid/"))
        if pdf and path.endswith(self.job+".pdf"):
            return b"%PDF-1.6 fake bytes"
        raise AssertionError(path)

    async def post(self, url, data, status=200, headers=None, client=None):
        res=await (client or self.client).post(url,headers=headers or self.admin,json=data)
        self.assertEqual(res.status,status,await res.text())
        if status<300:
            return await res.json()

    async def start(self, browser=False, defer=False):
        user=self.user
        client=self.client
        order=self.params()|dict(quantity=1,cdek_point="T2")
        if browser:
            client,user=await self.open_shop()
            order["contact"]="buyer@example.com"
            await self.verify(client,user,order["contact"])
        rate=await self.post("/api/cdek/buyer",dict(order,op="quote",code="T2"),200,user,client)
        self.assertEqual(rate["rate"]["fee"],25000)
        rate=rate["rate"]
        order.update(carrier="cdek",cdek_quote=rate["token"],expected_total=(rate["goods"]+rate["fee"])/100)
        await self.post("/api/orders",order,201,user,client)
        await self.post("/api/orders/1/pickup",{"pickup":True},409)
        await self.post(self.path,dict(op="preview",origin="T1"),409)
        if defer:
            body=dict(total=order["expected_total"])
            await self.post("/api/orders/1/defer",body,403,self.user)
            await self.post("/api/orders/1/defer",body)
            await self.post("/api/orders/1/defer",body)
        else:
            await self.post("/api/orders/1/paid",{})
            await self.post("/api/orders/1/stage",dict(stage="production"))
        await self.post("/api/delivery/1/cdek",dict(op="quote",code="T2"),409,user,client)
        self.fields=dict(name="Тест Получатель",city="Test",pickup="Test 2",phone="8 (999) 000 00 00",
                         pvz="T2",consent_version=shop.DELIVERY_CONSENT)
        await self.post("/api/delivery/1",dict(self.fields,pvz="T1"),409,user,client)
        await self.post("/api/delivery/1",self.fields,200,user,client)
        self.price=280
        self.assertFalse(self.posted)
        self.assertEqual(len((await self.post(self.path,dict(op="origins")))["points"]),1)
        p=await self.post(self.path,dict(op="preview",origin="T1"))
        self.assertEqual((p["rate"]["fee"],p["fee"],p["commission"]),(28000,0,0))
        self.assertEqual(p["prepaid"],25000)
        self.assertNotIn("Тест Получатель",json.dumps(p,ensure_ascii=False))
        self.confirm=dict(op="create",token=p["token"])
        self.buyer,self.auth=client,user
        return p

    async def test_defer_then_pay_without_restarting_production(self):
        await self.start(defer=True)
        await self.post("/api/orders/1/withdraw",{},409,self.user)
        await self.post("/api/orders/1/complete",{},409)
        await self.post("/api/orders/1/stage",dict(stage="sent"),409)
        await self.post(self.path,self.confirm)
        self.assertEqual(self.posted[0]["delivery_recipient_cost"]["value"],0)
        self.assertEqual(self.posted[0]["packages"][0]["items"][0]["payment"]["value"],0)
        await self.post("/api/orders/1/stage",dict(stage="sent"))
        with closing(database.get_connection()) as db:
            row=db.execute("SELECT * FROM live_orders").fetchone()
            self.assertIsNone(row["paid_at"])
            self.assertIsNone(row["completed_no"])
            self.assertIsNone(row["expires_at"])
            self.assertIsNone(db.execute("SELECT * FROM fiscal_receipts").fetchone())
        await self.post("/api/orders/1/paid",{})
        with closing(database.get_connection()) as db:
            row=db.execute("SELECT * FROM live_orders").fetchone()
            self.assertTrue(row["paid_at"])
            self.assertEqual(profiles.stage(db,row),"sent")
        self.assertEqual(len(self.posted),1)

    async def test_prepaid_freight_documents_and_tracking(self):
        p=await self.start()
        await self.post(self.path,self.confirm,403,self.user)
        await self.post(self.path,dict(op="create",token="bad"),409)
        self.assertFalse(self.posted)
        r=await self.post(self.path,self.confirm)
        self.assertEqual(r["cs"]["track"],self.track)
        self.assertEqual(self.posted[0]["delivery_recipient_cost"]["value"],0)
        item=self.posted[0]["packages"][0]["items"][0]
        self.assertEqual(item["payment"]["value"],0)
        self.assertEqual(item["cost"],p["goods"])
        self.assertEqual(self.posted[0]["recipient"]["phones"][0]["number"],"+79990000000")
        await self.post(self.path,self.confirm,409)
        await self.post("/api/orders/1/pickup",{"pickup":True},409)
        await self.post("/api/orders/1/cancel",{},409)
        await self.post("/api/cdek/setup",dict(op="disconnect"),409)
        await self.post("/api/orders/1/package",cdek.boxes(1)[0],409)
        await self.post("/api/delivery/1",self.fields,409,self.user)
        page=await (await self.client.get("/api/profile",headers=self.user)).json()
        self.assertEqual(page["orders"][0]["cs"],{"fee":0,"track":self.track})
        self.assertNotIn("delivery_form",page["orders"][0])
        self.assertEqual(page["orders"][0]["total"],p["goods"]+250)
        self.assertEqual(page["orders"][0]["cdek_fee"],25000)
        rows=(await self.post("/api/labels",{"op":"list"}))["items"]
        self.assertEqual([x["kind"] for x in rows],["work","ship"])
        batch=await self.post("/api/labels",dict(op="pdf",keys=[rows[1]["key"]]))
        self.assertEqual(batch["items"][0]["places"],1)
        self.assertTrue(base64.b64decode(batch["items"][0]["pdf"]).startswith(b"%PDF-"))
        invoice=await self.post(self.path,dict(op="invoice",number=self.track))
        self.assertTrue(base64.b64decode(invoice["pdf"]).startswith(b"%PDF-"))
        bot=AsyncMock()
        await self.post("/api/orders/1/stage",dict(stage="sent"))
        await profiles.notify(bot)
        await profiles.notify(bot)
        bot.send_message.assert_awaited_once()
        self.assertIn(self.track,bot.send_message.call_args.args[1])
        self.assertIn("Доставка уже оплачена",bot.send_message.call_args.args[1])
        await self.post("/api/orders/1/complete",{},409)
        self.status="DELIVERED"
        await self.post(self.path,dict(op="refresh"))
        await self.post("/api/orders/1/complete",{})
        self.assertEqual(len(self.posted),1)

    async def test_timeout_and_email(self):
        await self.start(True)
        self.timeout=True
        r=await self.post(self.path,self.confirm)
        self.assertFalse(r["cs"]["track"])
        await self.post(self.path,self.confirm,409)
        await self.post("/api/orders/1/stage",dict(stage="sent"),409)
        r=await self.post(self.path,dict(op="refresh"))
        self.assertEqual(r["cs"]["track"],self.track)
        self.assertEqual(len(self.posted),1)
        await self.post("/api/orders/1/stage",dict(stage="sent"))
        bot=AsyncMock()
        with patch("verification.mail_message") as send:
            await profiles.notify(bot)
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0],"buyer@example.com")
            self.assertIn(self.track,send.call_args.args[2])
        bot.send_message.assert_not_called()

    async def test_stale_preview_and_rejection(self):
        await self.start()
        await self.post("/api/orders/1/package",dict(cdek.boxes(1)[0],weight=420))
        await self.post(self.path,self.confirm,409)
        self.assertFalse(self.posted)
        r=await self.post(self.path,dict(op="preview",origin="T1"))
        with patch.object(shipping,"call",return_value=dict(requests=[dict(type="CREATE",state="INVALID")])):
            result=await self.post(self.path,dict(op="create",token=r["token"]))
            self.assertIsNone(result["cs"])
        await self.post("/api/orders/1/pickup",dict(pickup=True),409)

    async def test_invoice_with_delivery_and_quote_binding(self):
        self.enterContext(patch.dict("os.environ",KROOG_RK_MODE="live",KROOG_RK_SMZ="enabled",
                                     KROOG_RK_LIVE_1="one",KROOG_RK_LIVE_2="two"))
        self.price=250.37
        cdek._points["T2"]["cod"]=False
        data=self.params()|dict(quantity=1,carrier="cdek",cdek_point="T2")
        rate=(await self.post("/api/cdek/buyer",dict(data,op="quote",code="T2"),200,self.user))["rate"]
        total=(rate["goods"]+rate["fee"])/100
        await self.post("/api/orders",data,409,self.user)
        data.update(cdek_quote=rate["token"],expected_total=total)
        for change in (dict(cdek_point="T1"),dict(quantity=2),dict(expected_total=total-1)):
            await self.post("/api/orders",data|change,409,self.user)
        await self.post("/api/orders",data,409,self.headers(44))
        await self.post("/api/orders",data,201,self.user)
        link=(await self.post("/api/orders/1/invoice",dict(total=total)))["url"]
        site,_=await self.open_shop()
        response=await site.post("/robokassa/start",data=link.split("#")[1])
        self.assertEqual(response.status,200,await response.text())
        result=await response.json()
        self.assertEqual(result["shipping"],25037)
        fields=result["fields"]
        items=json.loads(unquote(fields["Receipt"]))["items"]
        self.assertEqual([item["sum"] for item in items],[rate["goods"]/100,self.price])
        self.assertEqual(items[1]["name"],"Доставка СДЭК")
        self.assertEqual(fields["OutSum"],f"{total:.2f}")
        num,amount=fields["InvId"],fields["OutSum"]
        for _ in range(2):
            r=await site.post("/robokassa/result",data=dict(InvId=num,OutSum=amount,
                              SignatureValue=robopay.sign(amount,num,"two")))
            self.assertEqual(r.status,200,await r.text())
        with closing(database.get_connection()) as db:
            self.assertEqual(tuple(db.execute("SELECT shipping,freight FROM finance_orders WHERE ref=1").fetchone()),(25037,25037))
            self.assertEqual(db.execute("SELECT count(*) FROM shop_delivery").fetchone()[0],1)

    async def test_agreed_pickup_does_not_create_delivery(self):
        await self.post("/api/orders",self.params()|dict(carrier="pickup"),201,self.user)
        await self.post("/api/orders/1/paid",{})
        await self.post("/api/orders/1/pickup",dict(pickup=False),409)
        with closing(database.get_connection()) as db:
            self.assertEqual(db.execute("SELECT pickup FROM shop_orders").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM shop_delivery").fetchone()[0],0)

    def test_multi_place_value(self):
        packages=shipping.packages(dict(quantity=11,goods=45001,boxes=cdek.boxes(11),
                                       items=[dict(quantity=6,per_piece=4000),dict(quantity=5,per_piece=5000)]))
        self.assertEqual([len(x["items"]) for x in packages],[5,5,1])
        lines=[l for p in packages for l in p["items"]]
        self.assertEqual(sum(shipping.cents(l["cost"]) for l in lines),4500100)
        self.assertTrue(all(l["payment"]["value"]==0 for l in lines))
