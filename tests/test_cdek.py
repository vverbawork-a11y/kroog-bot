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
