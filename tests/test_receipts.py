"""Offline checks. All calls to tax, Telegram and email are intercepted."""
from contextlib import closing
import os
import unittest
from unittest.mock import AsyncMock,patch
import database
import numbering
import npd_client as npd
import receipts
import test_robopay


class Fiscal(unittest.IsolatedAsyncioTestCase):
    fixture=test_robopay.PaymentTests
    asyncTearDown=fixture.asyncTearDown
    headers=fixture.headers
    params=fixture.params
    create=fixture.create
    callback=fixture.callback

    async def asyncSetUp(self):
        await self.fixture.asyncSetUp(self)
        self.enterContext(patch.dict(os.environ,KROOG_WEB_SECRET="z"*64))
        self.config=dict(platformStatus={"up":True},useCaptcha=False,useWebCaptcha=False)
        self.conditions=self.enterContext(patch.object(npd,"exchange",return_value=self.config))
        self.tax=self.enterContext(patch.object(npd,"call",side_effect=self.fake))
        self.mail=self.enterContext(patch("verification.mail_message"))
        self.bot=AsyncMock()
        self.sales=[]
        self.lost=False
        self.incomes=[]
        self.seller=npd.SELLER
        self.pay=dict(issue_receipt=True,total=self.total)

    async def fake(self,endpoint,body=None,**kwargs):
        if endpoint=="v2/auth/challenge/sms/start":
            return {"challengeToken":"private"}
        if endpoint=="v1/auth/challenge/sms/verify":
            return dict(token="fake-access",refreshToken="fake-refresh",profile={"inn":self.seller})
        if endpoint=="v1/income":
            self.sales.append(body)
            if self.lost:
                raise npd.Unavailable()
            return dict(approvedReceiptUuid="abc123456")
        if endpoint=="v1/incomes":
            self.assertIsNone(body)
            return dict(content=self.incomes)
        raise AssertionError(endpoint)

    def job(self):
        with closing(database.get_connection()) as db:
            return dict(db.execute("SELECT * FROM fiscal_receipts").fetchone())

    async def post(self,path,data,status=200,uid=42):
        r=await self.client.post(path,headers=self.headers(uid),json=data)
        self.assertEqual(r.status,status,await r.text())
        if status==200:
            return await r.json()

    async def connect(self,ok=True):
        start=await self.post("/api/npd",dict(op="start",phone="+79000000000"))
        self.assertNotIn("private",str(start))
        r=await self.post("/api/npd",dict(op="verify",code="123456",manual_only=True,
                            challenge=start["challenge"]),200 if ok else 409)
        if ok:
            self.assertTrue(r["connected"])
            self.assertNotIn(b"fake-access",npd.path().read_bytes())
            self.assertNotIn("fake-refresh",str(r))

    async def test_auth(self):
        await self.post("/api/npd",dict(op="start",phone="+79000000000"),403,43)
        self.tax.assert_not_called()
        self.seller="wrong"
        await self.connect(False)
        self.assertFalse(npd.path().exists())

    async def test_manual_once_and_resend(self):
        await self.connect()
        await self.post(self.url+"/paid",{},409)
        await self.post(self.url+"/paid",self.pay,403,43)
        await self.post(self.url+"/paid",dict(self.pay,total=1),409)
        await self.post(self.url+"/paid",self.pay)
        await self.post(self.url+"/paid",self.pay)
        for _ in range(3):
            await receipts.process(self.bot)
        self.assertEqual(len(self.sales),1)
        self.assertEqual(float(self.sales[0]["totalAmount"]),self.total)
        self.assertEqual(self.job()["state"],"sent")
        self.bot.send_message.assert_awaited_once()
        uid,body=self.bot.send_message.await_args.args
        self.assertEqual(uid,43)
        self.assertIn(receipts.url("abc123456"),body)
        for uid in (43,44):
            r=await self.client.get("/api/profile",headers=self.headers(uid))
            self.assertEqual("abc123456" in await r.text(),uid==43)
        await self.post(self.url+"/receipt",dict(op="resend"),403,43)
        await self.post(self.url+"/receipt",dict(op="resend"))
        await receipts.process(self.bot)
        self.assertEqual(len(self.sales),1)
        self.assertEqual(self.bot.send_message.await_count,2)
        self.mail.assert_not_called()
        await self.post("/api/npd",dict(op="disconnect"))
        self.assertFalse(npd.path().exists())

    async def test_web_mail(self):
        await self.connect()
        with closing(database.get_connection()) as db,db:
            db.execute("UPDATE shop_orders SET user_id=?,details=json_set(details,'$.contact','buyer@example.com')",(-(1<<61)-123,))
        await self.post(self.url+"/paid",self.pay)
        await receipts.process(self.bot)
        await receipts.process(self.bot)
        self.mail.assert_called_once()
        self.assertEqual(self.mail.call_args.args[0],"buyer@example.com")
        self.assertIn("abc123456",self.mail.call_args.args[2])
        self.bot.send_message.assert_not_called()

    def match(self):
        job=self.job()
        return dict(name=job["title"],operationTime=npd.stamp(job["paid"]),totalAmount=self.total,
                    approvedReceiptUuid="found123")

    async def test_lost_response_no_replay(self):
        await self.connect()
        self.lost=True
        await self.post(self.url+"/paid",self.pay)
        await receipts.process(self.bot)
        self.assertEqual(self.job()["state"],"lookup")
        await self.post(self.url+"/receipt",dict(op="resume"),409)
        for rows in ([dict(self.match(),name="different")],
                     [self.match(),dict(self.match(),approvedReceiptUuid="other123")],[self.match()]):
            self.incomes=rows
            with closing(database.get_connection()) as db,db:
                db.execute("UPDATE fiscal_receipts SET due=0")
            await receipts.process(self.bot)
            self.assertEqual(bool(self.job()["receipt"]),rows==[self.match()])
        await receipts.process(self.bot)
        self.assertEqual(len(self.sales),1)
        self.assertEqual(self.job()["state"],"sent")

    async def test_robokassa_only_lookup(self):
        await self.connect()
        await self.create()
        await self.callback()
        await self.callback()
        self.incomes=[self.match()]
        await receipts.process(self.bot)
        await receipts.process(self.bot)
        self.assertFalse(self.sales)
        self.assertEqual(self.job()["source"],"rk")
        self.assertEqual(self.job()["state"],"sent")
        self.bot.send_message.assert_awaited_once()

    async def test_private_count_and_completed_only(self):
        async def counts():
            r=await self.client.get("/api/orders",headers=self.admin)
            data=await r.json()
            return data["made"],data["fulfilled"]
        self.assertEqual(await counts(),(0,0))
        await self.post(self.url+"/made",dict(made=True),403,43)
        await self.post(self.url+"/made",dict(made=True))
        await self.post(self.url+"/complete",{},409)
        self.assertEqual(await counts(),(1,0))
        await self.post(self.url+"/paid",{})
        self.assertEqual(await counts(),(1,0))
        for _ in range(2):
            self.assertEqual((await self.post(self.url+"/complete",{}))["completed_no"],1)
        self.assertEqual(await counts(),(1,1))
        with closing(database.get_connection()) as db,db:
            for i,paid,cancelled,done in [(2,1,1,1),(3,None,0,1),(4,1,0,None),(5,1,0,5),(6,1,0,3),(7,1,0,2)]:
                db.execute("""INSERT INTO shop_orders(id,user_id,request_id,color_id,quantity,details,
                    paid_at,cancelled,completed_at) VALUES(?,111,?,1,1,'{}',?,?,?)""",(i,str(i),paid,cancelled,done))
            db.execute("INSERT INTO hidden_orders VALUES(7,1)")
            numbering.assign_completed(db)
            numbering.assign_completed(db)
            self.assertEqual([tuple(r) for r in db.execute("SELECT id,completed_no FROM shop_orders WHERE completed_no IS NOT NULL ORDER BY completed_no")],[(1,1),(6,2),(5,3)])
        with closing(database.get_connection()) as db,db:
            db.execute("INSERT INTO reviews(order_id,state,name,rating,submitted,body) VALUES(5,'published','test',5,1,'ok')")
        for uid in (42,43):
            r=await self.client.get("/api/reviews",headers=self.headers(uid))
            item=(await r.json())["items"][0]
            self.assertEqual(item["number"],3)
            self.assertEqual(item.get("manager_ref"),5 if uid==42 else None)

    async def test_seconds_and_restore_pending_sms(self):
        self.tax.side_effect=None
        self.tax.return_value={"challengeToken":"secret-response","expireIn":93}
        start=await self.post("/api/npd",dict(op="start",phone="8\xa0(900) 000‑00‑00"))
        self.assertEqual(self.tax.await_args.args[1]["phone"],"79000000000")
        st=await self.post("/api/npd",dict(op="status"))
        self.assertEqual(start["challenge"],st["challenge"])
        self.assertNotIn("secret-response",str(st))
        self.assertNotIn("790000",str(st))
        self.assertIn(st["expires_in"],(92,93))
        again=await self.client.post("/api/npd",headers=self.admin,json=dict(op="start",phone="9000000000"))
        self.assertEqual(again.status,429)
        self.assertIn(int(again.headers["Retry-After"]),(92,93))
        self.tax.assert_awaited_once()
        await self.post("/api/npd",{"op":"status"},403,43)

    async def test_network_failure_not_charged_as_sms(self):
        self.tax.side_effect=npd.Unavailable("tls")
        r=await self.client.post("/api/npd",headers=self.admin,json=dict(op="start",phone="9000000000"))
        self.assertEqual(r.status,409)
        self.assertIn("соединение",await r.text())
        self.assertGreater(int(r.headers["Retry-After"]),0)
        with closing(database.get_connection()) as db:
            self.assertEqual(db.execute("SELECT count FROM api_limits WHERE bucket='npd-sms-daily'").fetchone()[0],0)
        await self.post("/api/npd",dict(op="start",phone="9000000000"),429)
        self.tax.assert_awaited_once()

    async def test_remote_limit_overrides_short_timeout(self):
        self.tax.side_effect=npd.http_failure(429,401,{"message":"secret-response"})
        r=await self.client.post("/api/npd",headers=self.admin,json=dict(op="start",phone="9000000000"))
        self.assertEqual(r.status,429)
        self.assertEqual(r.headers["Retry-After"],"401")
        self.assertNotIn("secret-response",await r.text())
        st=await self.post("/api/npd",dict(op="status"))
        self.assertIn("ФНС",st["sms"]["note"])
        self.assertGreater(st["sms"]["wait"],390)
        await self.post("/api/npd",dict(op="start",phone="9000000000"),429)
        self.tax.assert_awaited_once()


    async def test_public_config_check_no_sms(self):
        await self.post("/api/npd",dict(op="diagnose"),403,43)
        self.conditions.assert_not_called()
        result=await self.post("/api/npd",dict(op="diagnose"))
        self.conditions.assert_awaited_once_with("v1/configuration")
        self.assertTrue(result["available"])
        self.assertIn("СМС не запрашивали",result["note"])
        self.assertEqual((await self.post("/api/npd",dict(op="status")))["sms"]["wait"],0)
        self.tax.assert_not_called()

    async def test_captcha_or_unknown_rules_stop_before_phone_and_limits(self):
        for config in [self.config|dict(useWebCaptcha=True),self.config|dict(useCaptcha=True),
                       self.config|dict(platformStatus={"up":False}),{},dict(useCaptcha=False),
                       self.config|dict(useWebCaptcha=0),self.config|dict(useCaptcha=None)]:
            self.conditions.return_value=config
            st=await self.post("/api/npd",dict(op="status"))
            self.assertFalse(st["login"]["available"])
            self.assertFalse(st["connected"])
            if config.get("useWebCaptcha") or config.get("useCaptcha"):
                self.assertIn("капча",st["login"]["note"])
            r=await self.client.post("/api/npd",headers=self.admin,json=dict(op="start",phone="9000000000"))
            self.assertEqual(r.status,409)
            self.assertEqual(r.headers.get("X-Kroog-SMS"),"unavailable")
            self.assertNotIn("Retry-After",r.headers)
            self.assertNotIn("900000",await r.text())
        self.conditions.side_effect=npd.Unavailable("network")
        await self.post("/api/npd",dict(op="start",phone="9000000000"),409)
        self.tax.assert_not_called()
        with closing(database.get_connection()) as db:
            self.assertFalse(db.execute("SELECT 1 FROM api_limits WHERE bucket LIKE 'npd-sms%'").fetchone())

    async def test_recheck_on_submit_and_web_payload(self):
        st=await self.post("/api/npd",dict(op="status"))
        self.assertTrue(st["login"]["available"])
        self.conditions.return_value=self.config|dict(useWebCaptcha=True)
        await self.post("/api/npd",dict(op="start",phone="9000000000"),409)
        self.tax.assert_not_called()
        self.conditions.return_value=self.config
        await self.connect()
        self.assertEqual(self.tax.await_args_list[0].args,("v2/auth/challenge/sms/start",{
            "deviceData":{"sourceType":"WEB"},"phone":"79000000000","requireTpToBeActive":True}))
        self.assertEqual(self.conditions.await_count,3)
        self.conditions.reset_mock()
        st=await self.post("/api/npd",dict(op="status"))
        self.assertTrue(st["connected"])
        self.conditions.assert_not_called()
        self.assertFalse(self.sales)

    async def test_422_uses_safe_category_without_phone_or_challenge(self):
        for code,expected in [("registration.sms.verification.not.expired","pending"),
                              ("phone.change.has.not.expire","pending"),
                              ("taxpayer.not.active","inactive"),("unrecognized","rejected")]:
            self.assertEqual(npd.http_failure(422,0,{"code":code}).reason,expected)
        self.tax.side_effect=npd.http_failure(422,0,{"errors":{"captchaToken":"private 79000000000"}})
        r=await self.client.post("/api/npd",headers=self.admin,json=dict(op="start",phone="9000000000"))
        self.assertEqual(r.status,409)
        self.assertEqual(r.headers.get("X-Kroog-SMS"),"unavailable")
        text=await r.text()
        self.assertIn("капча",text)
        self.assertIn("422",text)
        self.assertNotIn("private",text)
        self.assertNotIn("900000",text)
        self.tax.assert_awaited_once()
        with closing(database.get_connection()) as db:
            self.assertEqual(db.execute("SELECT count FROM api_limits WHERE bucket='npd-sms-daily'").fetchone()[0],0)

    async def test_sber_without_tax_login_manual_forward(self):
        pay=dict(method="sber",issue_receipt=False,total=self.total)
        await self.post(self.url+"/paid",pay,403,43)
        await self.post(self.url+"/paid",dict(pay,issue_receipt=True),409)
        await self.post(self.url+"/paid",dict(pay,total=1),409)
        await self.post(self.url+"/paid",dict(pay,method="other"),400)
        await self.post(self.url+"/paid",pay)
        await self.post(self.url+"/paid",pay)
        self.assertEqual(self.job()["state"],"sber")
        await receipts.process(self.bot)
        self.bot.send_message.assert_not_called()
        action=self.url+"/receipt"
        link=receipts.url("banklink1")
        body=dict(op="send_sber",checked=True,amount=self.total*100,link=link)
        await self.post(action,body,403,43)
        for bad in (None,1,"",link+"?a=b",link.replace(npd.SELLER,"0"*12),
                    link.replace("lknpd.nalog.ru","example.org"),link.replace("/print","/../print")):
            await self.post(action,dict(body,link=bad),400)
        await self.post(action,dict(body,checked=False),409)
        await self.post(action,dict(body,amount=1),409)
        await self.post(action,body)
        await self.post(action,body,409)
        await receipts.process(self.bot)
        await receipts.process(self.bot)
        self.bot.send_message.assert_awaited_once()
        self.assertIn(link,self.bot.send_message.await_args.args[1])
        self.assertEqual(self.job()["state"],"sent")
        self.tax.assert_not_called()
        self.conditions.assert_not_called()

    async def test_sber_never_issues_even_when_connected(self):
        await self.connect()
        self.tax.reset_mock()
        pay=dict(method="sber",issue_receipt=False,total=self.total)
        await self.post(self.url+"/paid",pay)
        self.assertTrue(self.job()["sber"])
        await self.post(self.url+"/paid",self.pay)
        for op in ("resume","lookup","resend"):
            await self.post(self.url+"/receipt",dict(op=op),409)
        await receipts.process(self.bot)
        self.assertEqual(self.job()["state"],"sber")
        with closing(database.get_connection()) as db,db:
            db.execute("UPDATE fiscal_receipts SET state='new'")
        await receipts.process(self.bot)
        self.assertEqual(self.job()["state"],"hold")
        self.tax.assert_not_called()
        self.bot.send_message.assert_not_called()

    async def test_sber_open_invoice_and_late_robokassa(self):
        await self.create()
        pay=dict(method="sber",issue_receipt=False,total=self.total)
        await self.post(self.url+"/paid",pay,409)
        await self.post(self.url+"/paid",dict(pay,invoice=int(self.num)))
        await self.callback()
        await receipts.process(self.bot)
        self.assertEqual(self.job()["state"],"sber")
        self.tax.assert_not_called()
        self.bot.send_message.assert_not_called()

    async def test_old_payment_preview_is_read_only(self):
        body=dict(op="preview_bank",link=receipts.url("banklink2"),amount=self.total*100)
        await self.post(self.url+"/receipt",body,409)
        await self.post(self.url+"/paid",{})
        await self.post(self.url+"/receipt",body,403,43)
        await self.post(self.url+"/receipt",dict(body,amount=1),409)
        await self.post(self.url+"/receipt",dict(body,link='https://invalid.example/'),400)
        self.assertEqual(await self.post(self.url+"/receipt",body),dict(preview=True,channel="Telegram"))
        await self.post(self.url+"/receipt",dict(body,op="send_sber",checked=True),409)
        await receipts.process(self.bot)
        self.mail.assert_not_called()
        self.bot.send_message.assert_not_called()
        self.tax.assert_not_called()
        with closing(database.get_connection()) as db:
            self.assertFalse(db.execute('SELECT * FROM fiscal_receipts').fetchall())

    async def test_sber_combined_rollback_and_retry(self):
        await self.connect()
        self.tax.reset_mock()
        paid=self.url+"/paid"
        receipt=dict(link=receipts.url("banklink3"),amount=self.total*100,checked=True)
        pay=dict(method="sber",issue_receipt=False,total=self.total,bank_check=receipt)
        await self.post(paid,pay,403,43)
        await self.post(paid,dict(pay,method="manual",issue_receipt=True),400)
        await self.post(paid,dict(pay,bank_check={}),400)
        await self.post(paid,dict(pay,bank_check=dict(receipt,amount=1)),409)
        await self.post(paid,dict(pay,bank_check=dict(receipt,checked=False)),409)
        with closing(database.get_connection()) as db:
            self.assertFalse(db.execute('SELECT paid_at FROM shop_orders').fetchone()[0])
            self.assertFalse(db.execute('SELECT * FROM fiscal_receipts').fetchall())
            self.assertFalse(db.execute('SELECT * FROM shop_delivery').fetchall())
        await self.post(paid,pay)
        self.assertEqual(self.job()["state"],"deliver")
        await self.post(paid,pay)
        await self.post(paid,dict(pay,bank_check=dict(receipt,link=receipts.url("otherlink"))),409)
        await receipts.process(self.bot)
        await self.post(paid,pay)
        await receipts.process(self.bot)
        self.assertEqual(self.job()["state"],"sent")
        self.bot.send_message.assert_awaited_once()
        self.assertIn(receipt["link"],self.bot.send_message.await_args.args[1])
        self.tax.assert_not_called()
        self.mail.assert_not_called()

    async def test_sber_combined_website(self):
        with closing(database.get_connection()) as db,db:
            db.execute("UPDATE shop_orders SET user_id=?,details=json_set(details,'$.contact','buyer@example.com')",(-(1<<61)-123,))
        receipt=dict(link=receipts.url("banklink4"),amount=self.total*100,checked=True)
        pay=dict(method="sber",issue_receipt=False,total=self.total,bank_check=receipt)
        await self.post(self.url+"/paid",pay)
        await receipts.process(self.bot)
        await receipts.process(self.bot)
        self.mail.assert_called_once()
        self.assertEqual(self.mail.call_args.args[0],"buyer@example.com")
        self.assertIn(receipt["link"],self.mail.call_args.args[2])
        self.tax.assert_not_called()
        self.bot.send_message.assert_not_called()
