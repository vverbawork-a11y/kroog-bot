import secrets
import unittest
from aiohttp.test_utils import TestServer, TestClient
import database
import shop
import website
import test_miniapp as existing


class BrowserTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = existing.MiniAppOrderTests.asyncSetUp
    asyncTearDown = existing.MiniAppOrderTests.asyncTearDown
    headers = existing.MiniAppOrderTests.headers
    params = existing.MiniAppOrderTests.params

    async def open_shop(self):
        server = TestClient(TestServer(shop.application(website=website.storefront(secrets.token_bytes(32)))))
        await server.start_server()
        self.addAsyncCleanup(server.close)
        page = await server.get("/")
        html = await page.text()
        self.assertNotIn("telegram.org", html)
        self.assertEqual(html.count('type="email"'), 2)
        cookie = page.cookies[website.COOKIE]
        self.assertTrue(cookie["secure"] and cookie["httponly"])
        return server, {"Origin":"https://kroogvinyl.ru","Cookie":cookie.OutputString(attrs=[])}

    async def test_checkout(self):
        server, headers = await self.open_shop()
        order = self.params() | {"contact":"vinyl+test@example.ru"}
        self.assertEqual((await server.post("/api/quote",json=order,headers=headers)).status,200)
        for status in [201,200]:
            r = await server.post("/api/orders", json=order, headers=headers)
            self.assertEqual(r.status,status,await r.text())
        self.assertEqual(database.get_color(1)["stock"],3)
        admin = await self.client.get("/api/orders",headers=self.headers(42))
        self.assertEqual(len((await admin.json())["orders"]),1)
        profile = await server.get("/api/profile",headers=headers)
        self.assertEqual((await profile.json())["count"],2)
        other = await server.get("/")
        second = await server.get("/api/profile",headers={"Cookie":other.cookies[website.COOKIE].OutputString(attrs=[])})
        self.assertEqual((await second.json())["count"],0)

    async def test_shared_stock_and_cancellation(self):
        server, h = await self.open_shop()
        catalog = await server.get("/api/catalog",headers=h|self.headers(42))
        self.assertFalse((await catalog.json())["admin"])
        order = self.params() | {"contact":"test@example.ru","quantity":4}
        result = await server.post("/api/orders",json=order,headers=h)
        ref = (await result.json())["id"]
        blocked = await self.client.post("/api/orders",headers=self.headers(43),json=self.params())
        self.assertIn(blocked.status,(400,409))
        self.assertEqual(database.get_color(1)["stock"],1)
        cancel = await self.client.post(f"/api/orders/{ref}/cancel",headers=self.headers(42),json={})
        self.assertEqual(cancel.status,200)
        self.assertEqual(database.get_color(1)["stock"],5)

    async def test_boundaries(self):
        server, h = await self.open_shop()
        self.assertEqual((await server.get("/api/catalog")).status,401)
        self.assertEqual((await server.get("/api/profile",headers={"Cookie":h["Cookie"]+"1"})).status,401)
        self.assertEqual((await server.get("/api/orders",headers=h|self.headers(42))).status,404)
        self.assertEqual((await self.client.get("/api/catalog",headers=h)).status,401)
        self.assertEqual((await server.post("/api/orders",headers=h,json=self.params())).status,400)
        self.assertEqual((await server.post("/api/orders",headers=h|{"Origin":"https://other.ru"},json={})).status,403)
        self.assertEqual((await self.client.post("/api/orders",headers=self.headers(43),
                         json=self.params()|{"contact":"me@example.ru"})).status,400)
        self.assertEqual(database.get_color(1)["stock"],5)
