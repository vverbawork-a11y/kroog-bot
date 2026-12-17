import os
import unittest
from contextlib import closing
from unittest.mock import patch
from aiohttp.test_utils import TestServer, TestClient
import database, finance, shop, website
import test_website as browser


class FinanceTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = browser.BrowserTests.asyncSetUp
    asyncTearDown = browser.BrowserTests.asyncTearDown
    headers = browser.BrowserTests.headers
    verify = browser.BrowserTests.verify

    async def test_access(self):
        path = "/api/finance"
        self.assertEqual((await self.client.get(path, headers=self.headers(43))).status,403)
        server = TestClient(TestServer(shop.application(website=website.storefront(b"k"*32))))
        await server.start_server()
        self.addAsyncCleanup(server.close)
        page = await server.get("/")
        h = {"Origin":"https://kroogvinyl.ru","Cookie":page.cookies[website.COOKIE].OutputString(attrs=[])}
        self.assertEqual((await server.get(path,headers=h)).status,403)
        await self.verify(server,h,"example@example.ru")
        self.assertEqual((await server.get(path,headers=h)).status,403)
        with patch.dict(os.environ,{"KROOG_WEB_SECRET":"k"*32}):
            for i,address in enumerate(["other@example.ru","example@example.ru",""]):
                payload = dict(op="access",revision=i,email=address)
                r = await self.client.post(path,headers=self.headers(42),json=payload)
                self.assertEqual(r.status,200,await r.text())
                self.assertEqual((await server.get(path,headers=h)).status,200 if i==1 else 403)
                if i==1:
                    self.assertEqual((await server.post(path,headers=h,json=payload)).status,403)
                    wrong = h | {"Origin":"https://other.ru"}
                    self.assertEqual((await server.post(path,headers=wrong,json={})).status,403)

    async def test_totals(self):
        with closing(database.get_connection()) as db, db:
            db.execute("""INSERT INTO shop_orders(user_id,request_id,color_id,quantity,details,paid_at)
                        VALUES(43,'a',1,2,'{"total":1000,"discount_rub":200,"label":true}',1735686000),
                        (44,'b',1,1,'{"total":500}',NULL)""")
            self.assertIsNone(finance.report(db,"2025")["total"]["profit"])
        finance.seed([100,30,10])
        finance.seed([200,40,20])
        path = "/api/finance?period=2025-01"
        async def save(data,code=200):
            r = await self.client.post(path,headers=self.headers(42),json=data)
            self.assertEqual(r.status,code,await r.text())
            if code==200:
                return (await r.json())["total"]
        data = dict(op="add",token="a"*32,amount=1000,day="2025-01-02",category="Сервисы")
        for _ in range(2):
            t = await save(data)
            self.assertEqual((t["count"],t["sales"],t["discount"],t["cost"],t["tax"],t["profit"]),
                             (1,100000,20000,22000,4000,73000))
        order = dict(op="order",ref=1,revision=0,shipping=10000,freight=9000,fee=2000,
                     rate=6,actual=None,refund=50000,returned="2025-02-01")
        await save(order|{"refund":120000},400)
        self.assertEqual((await save(order))["profit"],69400)
        await save(order,409)
        with closing(database.get_connection()) as db:
            report = finance.report(db,"2025")
            self.assertEqual(report["annual"],60000)
            self.assertEqual(report["groups"]["2025-02"]["profit"],-47000)
