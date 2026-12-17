"""Transactions for multiple colours, payment, self-cancellation and abuse limits."""
import asyncio
import time
import unittest
import database
import shop
import test_miniapp as fixtures


class Editions(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=fixtures.MiniAppOrderTests.asyncSetUp
    asyncTearDown=fixtures.MiniAppOrderTests.asyncTearDown
    headers=fixtures.MiniAppOrderTests.headers
    params=fixtures.MiniAppOrderTests.params

    def stock(self, n=50):
        for c in (1,3):
            database.set_stock(c,n)

    def left(self):
        return tuple(database.get_color(c)["stock"] for c in (1,3))

    def edition(self,a,b):
        return self.params() | dict(quantity=a+b,sleeve=False,label=False,
             items=[dict(color=1,quantity=a),dict(color=3,quantity=b)])

    async def post(self,path,payload,uid=43,status=201):
        r=await self.client.post("/api/"+path,headers=self.headers(uid),json=payload)
        self.assertEqual(r.status,status,await r.text())
        if status<300:
            return await r.json()

    async def action(self,order,action,uid=42,status=200):
        return await self.post(f'orders/{order["id"]}/{action}',{},uid,status)

    async def test_tiers(self):
        self.stock()
        for qty,discount,hours in [(2,0,24),(3,0,24),(4,0,6),(9,0,6),(10,5,6),(11,5,0),(24,5,0),(25,10,0),(50,10,0)]:
            result=await self.post("quote",self.edition(1,qty-1),status=200)
            self.assertEqual((result["percent"],result["reserve_hours"]),(discount,hours))
        order=await self.post("orders",self.edition(5,5))
        self.assertEqual(self.left(),(45,45))
        self.assertAlmostEqual(order["expires_at"]-time.time(),21600,delta=5)
        detail=await (await self.client.get(f'/api/orders/{order["id"]}',headers=self.headers(42))).json()
        self.assertEqual(detail["total"],44650)
        await self.action(order,"withdraw",44,404)
        await self.action(order,"withdraw",43)
        await self.action(order,"withdraw",43)
        self.assertEqual(self.left(),(50,50))

    async def test_single_colour_sellout_and_limit(self):
        self.stock(10)
        one=await self.post("orders",self.params()|{"quantity":10})
        self.assertEqual(self.left(),(0,10))
        second=await self.post("orders",self.params()|{"color":3})
        self.assertFalse(second["reserved"])
        await self.action(second,"cancel")
        self.assertEqual(self.left(),(0,10))
        await self.action(one,"paid")
        await self.action(one,"withdraw",43,409)
        self.assertTrue((await self.post("orders",self.params()|{"color":3}))["reserved"])

    async def test_two_orders_limit(self):
        self.stock()
        for expected in (True,True,False):
            self.assertEqual((await self.post("orders",self.params()))["reserved"],expected)
        self.assertEqual(self.left(),(46,50))

    async def test_checkout_and_payment_are_atomic(self):
        self.stock(12)
        order=await self.post("orders",self.edition(6,6))
        self.assertFalse(order["reserved"])
        self.assertEqual(self.left(),(12,12))
        database.set_stock(3,5)
        await self.action(order,"paid",status=409)
        self.assertEqual(self.left(),(12,5))
        database.set_stock(3,12)
        await self.action(order,"paid")
        await self.action(order,"paid")
        self.assertEqual(self.left(),(6,6))
        await self.action(order,"cancel")
        self.assertEqual(self.left(),(12,12))

    async def test_expiry_and_payment_reset(self):
        self.stock()
        for hours in [24,24,3,0]:
            order=await self.post("orders",self.edition(1,1))
            self.assertEqual(order["reserved"],bool(hours))
            if hours:
                self.assertAlmostEqual(order["expires_at"]-time.time(),hours*3600,delta=4)
                with database.get_connection() as db,db:
                    db.execute("UPDATE shop_orders SET expires_at=0 WHERE id=?",(order["id"],))
                shop.sweep_expired_orders()
                self.assertEqual(self.left(),(50,50))
        await self.action(order,"paid")
        self.assertTrue((await self.post("orders",self.params()))["reserved"])

    async def test_reject_duplicates_bad_total_and_second_colour_shortage(self):
        self.stock(5)
        data=self.edition(2,2)
        data["items"][1]["color"]=1
        await self.post("orders",data,status=400)
        await self.post("orders",self.edition(1,1)|{"quantity":1},status=400)
        await self.post("orders",self.edition(1,6),status=409)
        self.assertEqual(self.left(),(5,5))

    async def test_race_for_last_blanks(self):
        self.stock(2)
        responses=await asyncio.gather(*(self.client.post("/api/orders",headers=self.headers(uid),
            json=self.edition(2,2)) for uid in (43,44)))
        self.assertEqual(sorted(r.status for r in responses),[201,409])
        self.assertEqual(self.left(),(0,0))

    async def test_no_stock_inflation_after_expiry_and_legacy_restore(self):
        self.stock()
        large=await self.post("orders",self.edition(7,7))
        small=await self.post("orders",self.params())
        with database.get_connection() as db,db:
            db.execute("UPDATE shop_orders SET details=json_remove(details,'$.reserved','$.items') WHERE id=?",(small["id"],))
            db.execute("UPDATE shop_orders SET expires_at=0")
        shop.sweep_expired_orders()
        shop.sweep_expired_orders()
        self.assertEqual(self.left(),(50,50))
        await self.action(large,"paid",status=409)

    async def test_aged_expirations_and_customer_cancellations_do_not_count(self):
        self.stock()
        for _ in range(3):
            item=await self.post("orders",self.params())
            await self.action(item,"withdraw",43)
        for old in [False,True]:
            if old:
                with database.get_connection() as db,db:
                    db.execute("UPDATE shop_orders SET cancel_reason='expired',cancelled_at=?",(int(time.time())-86400*31,))
            info=await self.post("quote",self.params(),status=200)
            self.assertEqual(info["reserve_hours"],24)
