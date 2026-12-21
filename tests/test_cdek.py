import gzip
import json
import time
import unittest
from unittest.mock import patch
import test_website
import shop
import cdek

XML=b"""<PvzList><Pvz Code="T1" Status="ACTIVE" Type="PVZ" IsHandout="true"
countryCodeIso="RU" ownerCode="CDEK" CityCode="44" City="Test" Address="Test 1"
coordX="37" coordY="55" Phone="PRIVATE"><WeightLimit WeightMax="4"/></Pvz></PvzList>"""


class PickupTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=test_website.BrowserTests.asyncSetUp
    asyncTearDown=test_website.BrowserTests.asyncTearDown
    headers=test_website.BrowserTests.headers
    params=test_website.BrowserTests.params
    open_shop=test_website.BrowserTests.open_shop
    verify=test_website.BrowserTests.verify

    def test_directory(self):
        points,packed=cdek.parse(XML)
        self.assertNotIn(b"PRIVATE",gzip.decompress(packed))
        self.assertFalse(cdek.fits(points["T1"],{"weight":4001}))
        for raw in (XML.replace(b"ACTIVE",b"CLOSED"),XML.replace(b"true",b"false"),b"<!DOCTYPE x>"):
            with self.assertRaises(ValueError):
                cdek.parse(raw)

    async def test_browser_order(self):
        server,h=await self.open_shop()
        email="customer@example.ru"
        await self.verify(server,h,email)
        order=self.params()|dict(contact=email,quantity=1)
        self.assertEqual((await server.post("/api/orders",headers=h,json=order)).status,201)
        route="/api/delivery/1"
        self.assertEqual((await server.get(route,headers=h)).status,404)
        admin=self.headers(42)
        box=dict(weight=470,length=34,width=34,height=3,template=True)
        for uid,status in [(43,403),(42,200)]:
            self.assertEqual((await self.client.post("/api/orders/1/package",headers=self.headers(uid),json=box)).status,status)
        self.assertEqual((await self.client.post("/api/orders/1/paid",headers=admin,json={})).status,200)
        page=await (await server.get("/api/profile",headers=h)).json()
        self.assertEqual(page["orders"][0]["delivery_form"],"new")
        self.assertEqual((await self.client.post(route+"/cdek",headers=self.headers(43),json=dict(op="points"))).status,404)
        points,packed=cdek.parse(XML)
        data=dict(name="Test",city="Other",pickup="Other",phone="+70000000000",consent_version=shop.DELIVERY_CONSENT)
        with patch.multiple(cdek,_points=points,_bundle=packed,_timestamp=time.time(),rates_ready=lambda:False):
            res=await server.post(route+"/cdek",headers=h,json=dict(op="points"))
            self.assertEqual((await res.json())[0]["code"],"T1")
            res=await server.post(route+"/cdek",headers=h,json=dict(op="quote",code="T1"))
            self.assertIsNone((await res.json())["rate"])
            self.assertEqual((await server.post(route,headers=h,json=dict(data,pvz="bad"))).status,409)
            res=await (await server.post(route,headers=h,json=dict(data,pvz="T1"))).json()
            self.assertEqual(res["fields"]["pickup"],"Test 1")
            self.assertEqual(res["parcel"]["weight"],470)
            res=await (await server.post(route,headers=h,json=data)).json()
            self.assertNotIn("pvz",res["fields"])

    async def test_owner_setup_on_web_and_miniapp(self):
        import cdek_setup
        import website
        from unittest.mock import MagicMock
        url = "/api/cdek/setup"
        site,h = await self.open_shop()
        email = "owner@example.com"
        await self.verify(site,h,email)

        async def send(op,**data):
            return await site.post(url,headers=h,json=dict(op=op,**data))

        self.assertEqual((await send("status")).status,404)
        self.assertEqual((await self.client.post(url,headers=self.headers(43),json={"op":"status"})).status,403)
        with patch.object(website,"OWNER_EMAIL",email), patch.dict("os.environ",KROOG_WEB_SECRET="x"*64):
            self.assertEqual((await send("status")).status,404)
            pair = await self.client.post("/api/pair",headers=self.headers(42),json={})
            await site.post("/api/pair",headers=h,json=await pair.json())
            self.assertEqual(await (await send("status")).json(),{"saved":False})
            self.assertEqual((await send("connect",client_id="x")).status,400)
            keys = dict(client_id="sample-id",client_secret="sample-pass")
            post = MagicMock()

            def response(status,data):
                ctx = MagicMock()
                reply = ctx.__aenter__.return_value
                reply.status = status
                from unittest.mock import AsyncMock
                reply.json = AsyncMock(return_value=data)
                return ctx

            auth = response(200,dict(access_token="private-token"))
            calc = response(200,dict(tariff_codes=[
                {"delivery_mode":3,"delivery_sum":100},
                {"delivery_mode":4,"delivery_sum":"415.50"},
                {"delivery_mode":4,"delivery_sum":510}]))
            post.side_effect = [auth,calc,auth,calc,response(401,{}),auth,response(200,{"tariff_codes":[]})]
            with patch("aiohttp.ClientSession.post",post):
                res = await send("connect",**keys)
                expected = dict(saved=True,verified=True,price=415.50)
                self.assertEqual(await res.json(),expected)
                self.assertIn("no-store",res.headers["Cache-Control"])
                self.assertEqual(post.call_args_list[0].args[0],cdek.API+"oauth/token")
                self.assertEqual(post.call_args.args[0],cdek.API+"calculator/tarifflist")
                self.assertEqual(post.call_args.kwargs["json"],{"type":1,"from_location":{"code":44},
                    "to_location":{"code":137},"packages":cdek.boxes(1)})
                self.assertEqual(cdek_setup.read(),keys)
                encrypted = cdek_setup.path().read_bytes()
                self.assertNotIn(b"sample-pass",encrypted)
                self.assertEqual(cdek_setup.path().stat().st_mode & 0o777,0o600)
                self.assertEqual(await (await self.client.post(url,headers=self.headers(42),json={"op":"check"})).json(),expected)
                for _ in range(2):
                    res = await send("connect",client_id="other",client_secret="replacement")
                    self.assertEqual(res.status,409)
                    self.assertNotIn("replacement",await res.text())
                    self.assertEqual(cdek_setup.path().read_bytes(),encrypted)
                self.assertTrue(all(call.kwargs["allow_redirects"] is False for call in post.call_args_list))
                self.assertEqual(post.call_count,7)
                self.assertEqual(await (await send("status")).json(),{"saved":True})
                self.assertEqual(await (await send("disconnect")).json(),{"saved":False})
                self.assertFalse(cdek_setup.path().exists())

    async def test_cdek_setup_errors(self):
        import cdek_setup
        url = "/api/cdek/setup"
        headers = self.headers(42)
        keys = dict(op="connect",client_id="account",client_secret="sample-value")
        with patch("aiohttp.ClientSession.post",side_effect=TimeoutError), patch.dict("os.environ",KROOG_WEB_SECRET="x"*64):
            for bad in ["", "a\nb", "x"*513, 404]:
                res = await self.client.post(url,headers=headers,json={**keys,"client_secret":bad})
                self.assertEqual(res.status,400)
            res = await self.client.post(url,headers=headers,json=keys)
            self.assertEqual(res.status,409)
            self.assertNotIn("sample-value",await res.text())
            self.assertFalse(cdek_setup.path().exists())
            self.assertEqual((await self.client.post(url,headers=headers,json={"op":"check"})).status,409)
            self.assertEqual((await self.client.post(url,headers=headers,json=keys)).status,429)
