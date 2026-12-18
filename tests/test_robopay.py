from contextlib import closing
import os, hashlib, json, time, unittest
from urllib.parse import unquote
from unittest.mock import AsyncMock,patch
from aiohttp.test_utils import TestServer,TestClient
import database,shop,website,robopay
import test_miniapp as existing


class PaymentTests(unittest.IsolatedAsyncioTestCase):
    headers=existing.MiniAppOrderTests.headers
    params=existing.MiniAppOrderTests.params
    asyncTearDown=existing.MiniAppOrderTests.asyncTearDown

    async def asyncSetUp(self):
        await existing.MiniAppOrderTests.asyncSetUp(self)
        env=patch.dict(os.environ,KROOG_RK_MODE="live",KROOG_RK_SMZ="enabled",
                       KROOG_RK_LIVE_1="one",KROOG_RK_LIVE_2="two",
                       KROOG_RK_TEST_1="sample1",KROOG_RK_TEST_2="sample2")
        env.start()
        self.addCleanup(env.stop)
        self.site=TestClient(TestServer(shop.application(website=website.storefront(b"k"*32))))
        await self.site.start_server()
        self.addAsyncCleanup(self.site.close)
        p=self.params()|dict(sleeve=False,label=False,quantity=1)
        r=await self.client.post("/api/orders",headers=self.headers(43),json=p)
        self.assertEqual(r.status,201,await r.text())
        self.url="/api/orders/1"
        self.admin=self.headers(42)
        self.total=(await (await self.client.get(self.url,headers=self.admin)).json())["total"]

    async def create(self,test=False):
        path="/api/robokassa/test" if test else self.url+"/invoice"
        r=await self.client.post(path,headers=self.admin,json={"total":self.total})
        self.assertEqual(r.status,200,await r.text())
        self.link=(await r.json())["url"]
        r=await self.site.post("/robokassa/start",data=self.link.split("#")[1])
        self.assertEqual(r.status,200,await r.text())
        self.fields=(await r.json())["fields"]
        self.num=self.fields["InvId"]

    async def callback(self,key="two",amount=None,status=200):
        amount=amount or self.fields["OutSum"]+"0000"
        sig=hashlib.sha256(f"{amount}:{self.num}:{key}".encode()).hexdigest().upper()
        r=await self.site.post("/robokassa/result",data=dict(InvId=self.num,OutSum=amount,SignatureValue=sig))
        self.assertEqual(r.status,status,await r.text())
        if status==200:
            self.assertEqual(await r.text(),"OK"+self.num)

    def check(self,state,paid):
        with closing(database.get_connection()) as db:
            self.assertEqual(db.execute("SELECT state FROM rk_invoice WHERE id=?",(self.num,)).fetchone()[0],state)
            self.assertEqual(bool(db.execute("SELECT paid_at FROM live_orders").fetchone()[0]),paid)
            self.assertEqual(db.execute("SELECT count(*) FROM shop_delivery").fetchone()[0],int(paid))

    async def test_live(self):
        await self.create()
        num=self.num
        await self.create()
        self.assertEqual(num,self.num)
        self.assertNotIn("IsTest",self.fields)
        self.assertEqual(json.loads(unquote(self.fields["Receipt"]))["items"][0]["sum"],self.total)
        bot=AsyncMock()
        await robopay.notify(bot)
        await robopay.notify(bot)
        bot.send_message.assert_awaited_once()
        for uid in (43,44):
            p=await (await self.client.get("/api/profile",headers=self.headers(uid))).text()
            self.assertEqual(self.link in p,uid==43)
        for page in ("success","fail","pay"):
            self.assertEqual((await self.site.get("/robokassa/"+page)).status,200)
        await self.callback("sample2",status=403)
        await self.callback(amount="0.01",status=403)
        self.check("open",False)
        await self.callback()
        await self.callback()
        self.check("paid",True)
        self.assertEqual((await self.site.post("/robokassa/start",data=self.link.split("#")[1])).status,410)

    async def test_manual_collision(self):
        await self.create()
        await self.client.post(self.url+"/paid",headers=self.admin,json={})
        await self.callback()
        self.check("review",True)

    async def test_cancelled(self):
        await self.create()
        await self.client.post(self.url+"/withdraw",headers=self.headers(43),json={})
        await self.callback()
        self.check("review",False)

    async def test_sandbox(self):
        self.assertEqual((await self.client.post(self.url+"/invoice",headers=self.headers(43),json={})).status,403)
        os.environ["KROOG_RK_SMZ"]="off"
        self.assertEqual(robopay.mode(),"off")
        os.environ["KROOG_RK_MODE"]="test"
        await self.create(True)
        self.assertEqual(self.fields["IsTest"],"1")
        await self.callback("sample2")
        self.check("test",False)
