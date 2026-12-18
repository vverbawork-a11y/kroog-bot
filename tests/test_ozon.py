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
        self.assertEqual((await self.client.post(url,headers=self.headers(42),json={"op":"status"})).status,200)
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

    async def test_preview(self):
        method=1234567890123456
        keys=dict(client_id="app",client_secret="secret")
        price=dict(amount="240.00",currency_code="RUB")
        data=dict(method=str(method),phone="+70000000000",point="12",qty=5,amount="3000")
        with patch.object(oz,"read",return_value=keys),patch.object(oz,"authorize",return_value="token"),patch.object(oz,"save") as save,patch.object(oz,"query") as q:
            q.side_effect=[dict(delivery_points=[dict(delivery_point_id=12,shipment_method_ids=[method])]),
                           dict(delivery_points=[dict(delivery_point_id=12,full_address="test",is_active=True)]),
                           dict(can_be_delivered=True),
                           dict(results=[dict(request_id=101,posting=dict(estimated_delivery_cost=price,
                                estimated_insurance_cost=price,estimated_delivery_days=2))]),dict(can_be_delivered=False)]
            self.assertEqual(await oz.preview("points",data),dict(points=[dict(id="12",address="test")]))
            save.assert_not_called()
            self.assertEqual((await oz.preview("quote",data))["delivery"],"240.00")
            self.assertEqual(q.call_args.args[1],"order/checkout")
            posting=q.call_args.args[2]["postings"][0]
            self.assertEqual(posting["dimensions"],dict(length_mm=330,width_mm=330,height_mm=30,weight_g=1100))
            self.assertEqual(posting["shipment_method_id"],method)
            with self.assertRaises(oz.web.HTTPConflict):
                await oz.preview("quote",data)
            save.assert_called_once_with(dict(keys,method=str(method)))

    async def test_directory_filters(self):
        row=dict(delivery_point_id=1,full_address="Москва",is_active=True,coordinates=dict(latitude=55,longitude=37))
        listing=dict(delivery_points=[dict(delivery_point_id=1,shipment_method_ids=[7]),
            dict(delivery_point_id=2,shipment_method_ids=8)])
        with patch.object(oz,"query",side_effect=[listing|dict(next_cursor="a"),dict(delivery_points=[row,row|dict(delivery_point_id=2)]),
                listing,dict(delivery_points=[row])]) as q:
            self.assertEqual(await oz.collect(None,"7",0),[dict(code="1",city="",lat=55,lon=37,address="Москва")])
            self.assertEqual(q.call_args_list[2].args[2]["pagination"]["cursor"],"a")
        self.assertIsNone(oz.map_point(row|dict(is_active=False)))
        self.assertIsNone(oz.map_point(row|dict(coordinates={})))

    async def test_parity_and_access(self):
        import gzip,json,asyncio
        url="/api/ozon/setup"
        for op in ("status","directory","disconnect","quote","tile","connect"):
            self.assertEqual((await self.client.post(url,headers=self.headers(43),json=dict(op=op))).status,404)
        with patch.object(oz,"read",return_value=dict(method="123",client_id="x")),patch.object(oz,"_directory",None):
            async def fetch():
                return await self.client.post(url,headers=self.headers(42),json=dict(op="directory",method="123"))
            self.assertTrue((await (await fetch()).json())["loading"])
            body=dict(points=[dict(code="1")],loading=False)
            oz._directory=(("x","123"),asyncio.get_running_loop().time(),gzip.compress(json.dumps(body).encode()),True)
            self.assertEqual(await (await fetch()).json(),body)
