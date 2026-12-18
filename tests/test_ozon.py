from unittest.mock import patch, AsyncMock, MagicMock
import os
import unittest
import test_website
import ozon_delivery as oz
import cdek
import website


class DeliverySetup(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_website.BrowserTests.asyncSetUp
    asyncTearDown = test_website.BrowserTests.asyncTearDown
    headers = test_website.BrowserTests.headers
    open_shop = test_website.BrowserTests.open_shop
    verify = test_website.BrowserTests.verify

    def test_packing(self):
        for n in range(1,6):
            self.assertEqual(cdek.boxes(n),[dict(length=33,width=33,height=3,weight=100+n*200)])
        self.assertEqual([x["weight"] for x in cdek.boxes(11)],[1100,1100,300])

    async def test_setup(self):
        site,h=await self.open_shop()
        url="/api/ozon/setup"
        self.assertEqual((await self.client.post(url,headers=self.headers(42),json={})).status,404)
        email="owner@example.com"
        await self.verify(site,h,email)
        async def send(op,**kw):
            return await site.post(url,headers=h,json=dict(op=op,**kw))
        self.assertEqual((await send("status")).status,404)
        with patch.object(website,"OWNER_EMAIL",email), patch.dict(os.environ,KROOG_WEB_SECRET="x"*64):
            code=await self.client.post("/api/pair",headers=self.headers(42),json={})
            await site.post("/api/pair",headers=h,json=await code.json())
            self.assertEqual(await (await send("status")).json(),{"saved":False})
            post=MagicMock()
            r=post.return_value.__aenter__.return_value
            r.status=200
            r.json=AsyncMock(return_value=dict(access_token="never_expose_token",scope=oz.SCOPES))
            keys=dict(client_id="00000000-0000-0000-0000-000000000001",client_secret="dummy_secret")
            with patch("aiohttp.ClientSession.post",post):
                res=await send("connect",**keys)
                self.assertEqual(await res.json(),dict(saved=True,verified=True))
                self.assertNotIn(b"dummy_secret",oz.path().read_bytes())
                self.assertEqual(oz.path().stat().st_mode & 0o777,0o600)
                self.assertEqual(oz.read(),keys)
                self.assertEqual((await send("check")).status,200)
                r.status=302
                r.headers={"Location":"https://example.org/oauth/token"}
                self.assertEqual((await send("connect",**(keys|dict(client_secret="bad")))).status,502)
                self.assertEqual(post.call_count,3)
                self.assertEqual(oz.read(),keys)
                self.assertEqual((await send("disconnect")).status,200)
                self.assertFalse(oz.path().exists())
