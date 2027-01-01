"""Retail checkout. Real application, temporary DB, simulated providers and delivery."""
import asyncio
from contextlib import closing
from datetime import datetime, timezone
import json
import os
import time
import unittest
from unittest.mock import AsyncMock, patch
import uuid

import database
import finance
import npd_client as npd
import receipts
import shop
import test_miniapp
import test_website
import website
import yookassa_pay as yk


class Checkout(unittest.IsolatedAsyncioTestCase):
    headers=test_miniapp.MiniAppOrderTests.headers
    params=test_miniapp.MiniAppOrderTests.params
    asyncTearDown=test_miniapp.MiniAppOrderTests.asyncTearDown
    open_shop=test_website.BrowserTests.open_shop
    verify=test_website.BrowserTests.verify

    async def asyncSetUp(self):
        await test_miniapp.MiniAppOrderTests.asyncSetUp(self)
        self.owner=self.headers(42)
        self.buyer=self.headers(43)
        self.creates=[]
        self.charges=[]
        self.state="pending"
        self.changes={}
        self.bot=AsyncMock()
        self.key="live_"+uuid.uuid4().hex
        self.auth=dict(merchant="123456",key=self.key)
        self.remote={"test":False,"status":"enabled","account_id":"123456",
                     "payment_methods":["bank_card"],"fiscalization_enabled":False}
        self.pid=str(uuid.uuid4())
        self.url="https://yoomoney.ru/checkout/payments/v2/contract?orderId="+self.pid
        for p in (patch.dict(os.environ,KROOG_WEB_SECRET="x"*32,KROOG_RK_MODE="off"),
                  patch.object(yk,"api",self.api),patch.object(npd,"call",self.tax),
                  patch.object(npd,"access",AsyncMock(return_value="local-only"))):
            p.start()
            self.addCleanup(p.stop)
        self.mail=self.enterContext(patch("verification.mail_message"))
        npd.path().write_bytes(b"fixture")
        self.base="/api/orders/1"

    async def api(self,auth,endpoint,body=None,attempt=None):
        self.assertEqual(auth,("123456",self.key))
        if endpoint=="me":
            return self.remote
        if endpoint=="payments":
            self.creates.append((body,attempt))
            self.assertTrue(body["capture"])
            self.assertNotIn("receipt",body)
            self.assertNotIn(self.key,str(body))
            if getattr(self,"timeout",False):
                self.timeout=False
                raise yk.Problem("Нет ответа")
        else:
            self.assertEqual(endpoint,"payments/"+self.pid)
        intent,nonce=self.creates[-1]
        obj=dict(id=self.pid,recipient={"account_id":"123456"},test=False,status=self.state,
                 paid=self.state=="succeeded",metadata=intent["metadata"],amount=intent["amount"])
        if self.state=="pending":
            obj["confirmation"]={"type":"redirect","confirmation_url":self.url}
        elif self.state=="succeeded":
            obj["captured_at"]=datetime.now(timezone.utc).isoformat()
            obj["income_amount"]={"currency":"RUB","value":yk.amount_text(finance.cents(self.total)-427)}
        return {**obj,**self.changes}

    async def tax(self,endpoint,body=None,**kwargs):
        if endpoint=="v1/user":
            return {"inn":npd.SELLER}
        if endpoint=="v1/income":
            self.charges.append(body)
            if getattr(self,"lost",False):
                raise npd.Unavailable()
            return dict(approvedReceiptUuid="receipt123")
        if endpoint=="v1/incomes":
            return {"content":[dict(self.charges[0],approvedReceiptUuid="receipt123")]}
        raise AssertionError(endpoint)

    async def post(self,path,payload,status=200,headers=None):
        r=await self.client.post(path,json=payload,headers=headers or self.owner)
        self.assertEqual(r.status,status,await r.text())
        self.assertNotIn(self.key,await r.text())
        if status==200:
            return await r.json()

    async def start(self,pickup=False,web=False):
        result=await self.post("/api/checkout",dict(op="connect",revision=0,**self.auth))
        self.assertEqual(result["provider"],"off")
        self.assertNotIn(self.key.encode(),yk.path().read_bytes())
        self.assertEqual(yk.path().stat().st_mode & 0o077,0)
        await self.post("/api/checkout",dict(op="select",revision=1,provider="yk",auto_receipt=True))
        data=self.params()|dict(quantity=1,label=False,sleeve=False)
        if pickup:
            data.update(carrier="pickup",pickup_payment="online")
        if web:
            self.site,self.h=await self.open_shop()
            await self.verify(self.site,self.h,"buyer@example.org")
            r=await self.site.post("/api/orders",json=data|dict(contact="buyer@example.org"),headers=self.h)
            self.assertEqual(r.status,201,await r.text())
        else:
            await self.post("/api/orders",data,201,self.buyer)
        data=await (await self.client.get(self.base,headers=self.owner)).json()
        self.assertEqual(data["provider"],"yk")
        self.total=data["total"]
        self.intent=dict(total=self.total,provider="yk",retail=True)

    def due(self):
        with closing(database.get_connection()) as db,db:
            db.execute("UPDATE yk_invoice SET due=0")
            db.execute("UPDATE fiscal_receipts SET due=0")

    async def pay(self):
        res=await self.post(self.base+"/invoice",self.intent)
        self.assertEqual(res["url"],self.url)
        await yk.notify(self.bot)
        self.state="succeeded"
        self.due()
        await asyncio.gather(yk.poll(),yk.poll())
        with closing(database.get_connection()) as db:
            self.assertEqual(yk.invoice(db,1)["state"],"paid")
            self.assertEqual(receipts.view(db,1)["source"],"yk")

    async def test_complete_order_once(self):
        await self.start()
        await self.pay()
        self.assertIn(self.url,self.bot.send_message.await_args.args[1])
        inv=self.creates[0][1]
        yk.record(inv,await self.api(("123456",self.key),"payments/"+self.pid),is_get=True)
        for i in range(3):
            await receipts.process(self.bot)
        self.assertEqual(len(self.charges),1)
        self.assertEqual(self.charges[0]["totalAmount"],yk.amount_text(finance.cents(self.total)))
        self.assertIn("receipt123",self.bot.send_message.await_args.args[1])
        with closing(database.get_connection()) as db:
            report=finance.report(db,None)
            self.assertEqual(report["total"]["fee"],427)
            self.assertEqual(report["total"]["net"],finance.cents(self.total))
            self.assertEqual(report["orders"][0]["payment_id"],self.pid)
            self.assertEqual(report["orders"][0]["provider"],"ЮKassa")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM shop_delivery").fetchone()[0],1)
            self.assertEqual(receipts.view(db,1)["state"],"sent")
        order=(await (await self.client.get("/api/profile",headers=self.buyer)).json())["orders"][0]
        self.assertNotIn("payment_url",order)
        self.assertIn("receipt123",order["receipt_url"])
        await self.post(self.base+"/invoice",self.intent,409)
        await self.post(self.base+"/paid",{},409)
        self.assertEqual(len(self.creates),1)

    async def test_web_pickup(self):
        await self.start(pickup=True,web=True)
        await self.pay()
        await receipts.process(self.bot)
        await receipts.process(self.bot)
        self.assertEqual(self.mail.call_count,2)
        self.assertIn(self.url,self.mail.call_args_list[0].args[2])
        self.assertEqual(self.mail.call_args.args[0],"buyer@example.org")
        self.assertIn("receipt123",self.mail.call_args.args[2])
        with closing(database.get_connection()) as db:
            self.assertFalse(db.execute("SELECT * FROM shop_delivery").fetchone())

    async def test_admin_only_key_and_issuer(self):
        path="/api/checkout"
        payload=dict(op="connect",revision=0,**self.auth)
        await self.post(path,payload,403,self.buyer)
        await self.post(path,payload|dict(key="test_"+uuid.uuid4().hex),409)
        for k,v in (("test",True),("status","disabled"),("account_id","123"),("fiscalization_enabled",True)):
            with patch.dict(self.remote,{k:v}):
                await self.post(path,payload,409)
        self.assertFalse(yk.path().exists())
        await self.post(path,payload)
        npd.path().unlink()
        await self.post(path,dict(op="select",revision=1,provider="yk",auto_receipt=True),409)
        self.assertFalse(self.charges)
        public=await (await self.client.get("/api/catalog",headers=self.buyer)).json()
        self.assertIsNone(public["checkout"])
        self.assertFalse(public["online_payment"])

    async def test_website_admin(self):
        site,h=await self.open_shop()
        email="owner@example.org"
        await self.verify(site,h,email)
        with patch.object(website,"OWNER_EMAIL",email):
            req=dict(op="connect",revision=0,**self.auth)
            self.assertEqual((await site.post("/api/checkout",headers=h,json=req)).status,404)
            pair=await self.post("/api/pair",{})
            self.assertEqual((await site.post("/api/pair",headers=h,json=pair)).status,200)
            wrong=h|{"Origin":"https://other.invalid"}
            self.assertEqual((await site.post("/api/checkout",headers=wrong,json=req)).status,403)
            r=await site.post("/api/checkout",headers=h,json=req)
            self.assertEqual(r.status,200,await r.text())
            self.assertNotIn(self.key,await r.text())

    async def test_switch_does_not_replace_open_order(self):
        await self.start()
        await self.post(self.base+"/invoice",self.intent|dict(total=1),409)
        await self.post(self.base+"/invoice",self.intent,403,self.buyer)
        await self.post(self.base+"/invoice",self.intent)
        with patch.dict(os.environ,KROOG_RK_MODE="live",KROOG_RK_SMZ="enabled",
                        KROOG_RK_LIVE_1="alpha",KROOG_RK_LIVE_2="beta"):
            await self.post("/api/checkout",dict(op="select",revision=2,provider="rk"))
            r=await self.post(self.base+"/invoice",self.intent)
            self.assertEqual(r["url"],self.url)
            self.assertEqual(len(self.creates),1)
            await self.post(self.base+"/paid",{},409)
            await self.post(self.base+"/cancel",{},409)
            await self.post(self.base+"/withdraw",{},409,self.buyer)
            with closing(database.get_connection()) as db,db:
                shop.expire_orders(db,int(time.time())+7*86400)
                self.assertFalse(db.execute("SELECT cancelled FROM live_orders").fetchone()[0])
            self.state="canceled"
            self.due()
            await yk.poll()
            r=await self.post(self.base+"/invoice",dict(total=self.total,provider="rk"))
            self.assertIn("/robokassa/",r["url"])
            self.assertFalse(self.charges)

    async def test_timeout_and_restart(self):
        await self.start()
        self.timeout=True
        await self.post(self.base+"/invoice",self.intent,409)
        shop.setup()
        self.due()
        await yk.poll()
        self.assertEqual(len(self.creates),2)
        self.assertEqual(*self.creates)
        self.lost=True
        self.state="succeeded"
        self.due()
        await yk.poll()
        for i in range(4):
            self.due()
            await receipts.process(self.bot)
        self.assertEqual(len(self.charges),1)
        with closing(database.get_connection()) as db:
            self.assertEqual(receipts.view(db,1)["state"],"sent")

    async def test_wrong_test_merchant_id_metadata_amount(self):
        await self.start()
        await self.post(self.base+"/invoice",self.intent)
        self.state="succeeded"
        obj=await self.api(("123456",self.key),"payments/"+self.pid)
        with closing(database.get_connection()) as db:
            inv=yk.invoice(db,1)
        for patch_ in (dict(test=True),dict(test=0),dict(id=str(uuid.uuid4())),dict(metadata={}),
                       dict(amount={"value":"1.00","currency":"RUB"}),dict(recipient={"account_id":"7"})):
            self.assertFalse(yk.verified(inv,obj|patch_))
        self.changes["test"]=True
        self.due()
        await yk.poll()
        with closing(database.get_connection()) as db:
            self.assertEqual(yk.invoice(db,1)["state"],"review")
            self.assertIsNone(db.execute("SELECT paid_at FROM live_orders").fetchone()[0])
            self.assertIsNone(receipts.view(db,1))
        self.assertFalse(self.charges)


    async def test_goods_delivery_fee_and_double_click(self):
        await self.start()
        with closing(database.get_connection()) as db,db:
            db.execute("""UPDATE shop_orders SET details=json_set(details,'$.carrier','cdek',
                          '$.cdek_fee',32550) WHERE id=1""")
        await self.post(self.base+"/invoice",self.intent|dict(retail=False),409)
        await self.post(self.base+"/invoice",self.intent)
        await self.post(self.base+"/invoice",self.intent)
        self.assertEqual(len(self.creates),1)
        self.state="succeeded"
        self.due()
        await yk.poll()
        await receipts.process(self.bot)
        gross=finance.cents(self.total)
        self.assertEqual([finance.cents(line["amount"]) for line in self.charges[0]["services"]],
                         [gross-32550,32550])
        with closing(database.get_connection()) as db:
            total=finance.report(db,None)["total"]
            self.assertEqual((total["shipping"],total["sales"],total["fee"]),(32550,gross-32550,427))

    async def test_paid_during_create_requires_get(self):
        await self.start()
        self.state="succeeded"
        await self.post(self.base+"/invoice",self.intent,409)
        with closing(database.get_connection()) as db:
            self.assertIsNone(receipts.view(db,1))
        self.changes["refunded_amount"]={"value":"1.00","currency":"RUB"}
        await yk.poll()
        with closing(database.get_connection()) as db:
            self.assertEqual(yk.invoice(db,1)["state"],"review")
            self.assertIsNone(receipts.view(db,1))
            self.assertEqual(finance.report(db,None)["total"]["count"],0)

    async def test_refuse_new_request_past_idempotency_window(self):
        await self.start()
        self.timeout=True
        await self.post(self.base+"/invoice",self.intent,409)
        with closing(database.get_connection()) as db,db:
            db.execute("UPDATE yk_invoice SET created=created-90000, due=0")
        await yk.poll()
        self.assertEqual(len(self.creates),1)
        with closing(database.get_connection()) as db:
            self.assertEqual(yk.invoice(db,1)["state"],"review")

    async def test_missing_tax_connection_blocks_issue_and_alerts_after_payment(self):
        await self.start()
        npd.path().unlink()
        await self.post(self.base+"/invoice",self.intent,409)
        self.assertFalse(self.creates)
        npd.path().write_bytes(b"fixture")
        await self.post(self.base+"/invoice",self.intent)
        npd.path().unlink()
        self.state="succeeded"
        self.due()
        await yk.poll()
        await yk.notify(self.bot)
        self.assertIn("Моего налога",self.bot.send_message.await_args_list[0].args[1])
        with closing(database.get_connection()) as db:
            self.assertEqual(receipts.view(db,1)["state"],"auth")
            self.assertEqual(yk.invoice(db,1)["state"],"paid")
        self.assertFalse(self.charges)

    async def test_external_mode_explicit_no_npd_and_checked_link_only(self):
        await self.start(web=True)
        npd.path().unlink()
        change=dict(op="select",revision=2,provider="yk",auto_receipt=False)
        await self.post("/api/checkout",change,409)
        await self.post("/api/checkout",change|dict(external_receipt=True,auto_receipt=True),409)
        res=await self.post("/api/checkout",change|dict(external_receipt=True))
        self.assertTrue(res["external"] and res["ready"])
        await self.post(self.base+"/invoice",self.intent,409)
        self.intent["external_receipt"]=True
        await self.pay()
        await yk.notify(self.bot)
        self.assertIn("Ручной чек",self.bot.send_message.await_args.args[1])
        npd.path().write_bytes(b"fixture")
        await self.post("/api/checkout",dict(op="select",revision=3,provider="yk",auto_receipt=True))
        await receipts.process(self.bot)
        order=await (await self.client.get(self.base,headers=self.owner)).json()
        self.assertTrue(order["external_receipt"])
        self.assertEqual(order["fiscal"]["state"],"external")
        url=receipts.url("manual123")
        data=dict(op="send_yk",amount=finance.cents(self.total),link=url,checked=True)
        path=self.base+"/receipt"
        await self.post(path,data,403,self.buyer)
        await self.post(path,data|dict(checked=False),409)
        await self.post(path,data|dict(amount=5),409)
        await self.post(path,data|dict(link="https://invalid.example/"),400)
        for op in ("resume","send_sber","lookup"):
            await self.post(path,data|dict(op=op),409)
        await self.post(path,data)
        await self.post(path,data,409)
        await receipts.process(self.bot)
        self.assertIn(url,self.mail.call_args.args[2])
        self.assertFalse(self.charges)
        with closing(database.get_connection()) as db:
            self.assertEqual(receipts.view(db,1)["state"],"sent")
            self.assertEqual(finance.report(db,None)["total"]["fee"],427)

    async def test_auto_invoice_stays_auto_and_no_legacy_flag(self):
        self.remote.pop("fiscalization_enabled")
        with patch.dict(self.remote,{"fiscalization":{"provider":"yookassa"}}):
            await self.post("/api/checkout",dict(op="connect",revision=0,**self.auth),409)
        await self.start()
        await self.post(self.base+"/invoice",self.intent|dict(external_receipt=True),409)
        await self.post(self.base+"/invoice",self.intent)
        await self.post("/api/checkout",dict(op="select",revision=2,provider="yk",auto_receipt=False,external_receipt=True))
        self.state="succeeded"
        self.due()
        await yk.poll()
        data=dict(op="send_yk",amount=finance.cents(self.total),link=receipts.url("manual123"),checked=True)
        await self.post(self.base+"/receipt",data,409)
        for i in range(3):
            await receipts.process(self.bot)
        self.assertEqual(len(self.charges),1)
        self.assertIn("receipt123",self.bot.send_message.await_args.args[1])

    async def machine(self,key,op,*,expected=200,**data):
        result=await self.site.post("/api/receipt-device",headers={"Authorization":"Bearer "+key},
                                    json=dict(op=op,**data))
        self.assertEqual(result.status,expected,await result.text())
        if expected==200:
            self.assertIn("no-store",result.headers["Cache-Control"])
            return await result.json()

    async def prepare_machine(self,*,sber=False,web=False):
        if sber:
            self.remote["payment_methods"].append("sberbank")
        await self.start(web=web)
        if not web:
            self.site,self.h=await self.open_shop()
        npd.path().unlink()
        pair=await self.post("/api/checkout",dict(op="pair_browser",revision=2))
        self.assertFalse(pair["device"]["paired"])
        key=pair["pair"]
        response=await self.machine(key,"pair")
        await self.machine(key,"pair",expected=403)
        self.device=response["device"]
        self.assertEqual(response["seller"],npd.SELLER)
        await self.machine(self.device,"poll",state="ok",seller="0"*12)
        selection=dict(op="select",revision=3,provider="yk",auto_receipt=True,browser_receipt=True)
        await self.post("/api/checkout",selection,409)
        self.pulse=dict(state="ok",seller=npd.SELLER)
        await self.machine(self.device,"poll",**self.pulse)
        r=await self.post("/api/checkout",selection)
        self.assertTrue(r["browser"] and r["ready"])
        self.assertNotIn(self.device,str(r))
        self.intent["browser_receipt"]=True
        if sber:
            self.intent["sberpay"]=True
            self.changes["payment_method"]={"type":"sberbank"}

    async def machine_sale(self):
        await self.pay()
        await receipts.process(self.bot)
        self.assertFalse(self.charges)
        sale=(await self.machine(self.device,"poll",**self.pulse))["sale"]
        self.assertEqual(sale["total"],yk.amount_text(finance.cents(self.total)))
        self.assertNotIn("contact",str(sale))
        self.assertFalse((await self.machine(self.device,"poll",**self.pulse))["sale"])
        self.auth_sale=dict(job=sale["job"],seller=npd.SELLER,
                            title=sale["items"][0]["name"],cents=finance.cents(self.total))
        await self.machine(self.device,"authorize",expected=409,**(self.auth_sale|dict(cents=1)))
        await self.machine(self.device,"done",job=sale["job"],receipt="receipt123",expected=409)
        self.assertTrue((await self.machine(self.device,"authorize",**self.auth_sale))["authorized"])
        await self.machine(self.device,"authorize",expected=409,**self.auth_sale)
        return sale["job"]

    async def test_machine_sberpay_order_and_delivery(self):
        await self.prepare_machine(sber=True)
        await self.post(self.base+"/invoice",self.intent|dict(browser_receipt=False),409)
        job=await self.machine_sale()
        self.assertEqual(self.creates[0][0]["payment_method_data"],dict(type="sberbank"))
        await self.machine(self.device,"done",job=job,receipt="receipt123")
        await self.machine(self.device,"done",job=job,receipt="receipt123",expected=409)
        for _ in range(3):
            await receipts.process(self.bot)
        self.assertFalse(self.charges)
        self.assertIn("receipt123",self.bot.send_message.await_args.args[1])
        with closing(database.get_connection()) as db:
            report=finance.report(db,None)
            self.assertEqual(report["orders"][0]["provider"],"SberPay · ЮKassa")
            self.assertEqual(report["total"]["fee"],427)
            self.assertEqual(receipts.view(db,1)["state"],"sent")

    async def test_machine_website_delivery(self):
        await self.prepare_machine(web=True)
        job=await self.machine_sale()
        self.assertNotIn("payment_method_data",self.creates[0][0])
        await self.machine(self.device,"done",job=job,receipt="receipt123")
        await receipts.process(self.bot)
        self.assertIn("receipt123",self.mail.call_args.args[-1])
        self.assertEqual(self.mail.call_count,2)
        self.assertFalse(self.charges)

    async def test_machine_unknown_never_reissues(self):
        await self.prepare_machine()
        job=await self.machine_sale()
        self.due()
        for _ in range(3):
            self.assertIsNone((await self.machine(self.device,"poll",**self.pulse))["sale"])
            await receipts.process(self.bot)
        await self.machine(self.device,"done",job=job,receipt="receipt123",expected=409)
        with closing(database.get_connection()) as db:
            self.assertEqual(receipts.view(db,1)["state"],"review")
        self.assertFalse(self.charges)

    async def test_machine_revocation_offline_and_unsupported_provider(self):
        await self.prepare_machine()
        await self.post(self.base+"/invoice",self.intent|dict(sberpay=True),409)
        await self.machine(self.device,"poll",state="offline")
        await self.post(self.base+"/invoice",self.intent,409)
        self.assertFalse(self.creates)
        await self.machine(self.device,"poll",**self.pulse)
        job=await self.machine_sale()
        s=await self.post("/api/checkout",dict(op="forget_browser",revision=4))
        self.assertEqual(s["provider"],"off")
        await self.machine(self.device,"poll",expected=403,**self.pulse)
        await self.machine(self.device,"done",job=job,receipt="receipt123",expected=403)
        with closing(database.get_connection()) as db:
            self.assertEqual(receipts.view(db,1)["state"],"review")
        self.assertFalse(self.charges)
