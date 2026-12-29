from contextlib import closing
import os
import time
import unittest
import database
import reservations
import robopay
import shop
import test_robopay


class Holds(unittest.IsolatedAsyncioTestCase):
    fixture = test_robopay.PaymentTests
    asyncSetUp = fixture.asyncSetUp
    asyncTearDown = fixture.asyncTearDown
    headers = fixture.headers
    params = fixture.params
    create = fixture.create
    callback = fixture.callback
    check = fixture.check

    async def change(self, flag, status=200, uid=42):
        r=await self.client.post(self.url+"/reservation",headers=self.headers(uid),json={"indefinite":flag})
        self.assertEqual(r.status,status,await r.text())

    async def test_hold_to_online(self):
        os.environ["KROOG_RK_MODE"]="test"
        await self.change(True,403,43)
        await self.change(True)
        await self.change(True)
        with closing(database.get_connection()) as db,db:
            self.assertEqual(shop.expire_orders(db,int(time.time())+31536000),0)
        p=await (await self.client.get("/api/profile",headers=self.headers(43))).json()
        self.assertTrue(p["orders"][0]["indefinite"])
        self.assertIsNone(p["orders"][0]["expires_at"])
        os.environ["KROOG_RK_MODE"]="live"
        await self.create()
        old=self.num
        with closing(database.get_connection()) as db,db:
            db.execute("UPDATE rk_invoice SET deadline=1 WHERE id=?",(old,))
        await self.create()
        self.assertNotEqual(old,self.num)
        await self.callback()
        self.check("paid",True)
        await self.change(False,409)

    async def test_closed_invoice_is_not_a_test(self):
        await self.change(True)
        await self.create()
        old=self.num
        with closing(database.get_connection()) as db,db:
            db.execute("UPDATE rk_invoice SET deadline=1 WHERE id=?",(old,))
        await self.create()
        self.num=old
        await self.callback("sample2",status=403)
        await self.callback()
        self.check("review",False)
        self.assertEqual((await self.site.post("/robokassa/start",data=self.link.split("#")[1])).status,410)
        await self.change(False,409)

    async def test_resume_timer_and_expire(self):
        left=database.get_color(1)["stock"]
        await self.change(True)
        await self.change(False)
        self.assertEqual(database.get_color(1)["stock"],left)
        with closing(database.get_connection()) as db,db:
            row=db.execute("SELECT * FROM live_orders WHERE id=1").fetchone()
            self.assertFalse(row["indefinite"])
            self.assertGreater(row["expires_at"],time.time()+86000)
            db.execute("UPDATE shop_orders SET expires_at=1")
        await self.change(True,409)
        self.assertEqual(database.get_color(1)["stock"],5)
        await self.change(True,409)
        self.assertEqual(database.get_color(1)["stock"],5)

    async def test_one_time_extension_uses_display_number(self):
        with closing(database.get_connection()) as db,db:
            db.execute("ALTER TABLE shop_orders DROP COLUMN indefinite")
            db.execute("INSERT INTO order_series VALUES(1,11,1)")
            db.execute("UPDATE shop_orders SET id=19,created_at='2026-12-29 09:30:00'")
            reservations.install_holds(db)
            row=db.execute("SELECT * FROM live_orders WHERE display_no=8").fetchone()
            self.assertTrue(row["indefinite"])
            self.assertIsNone(row["expires_at"])
            db.execute("UPDATE shop_orders SET indefinite=0,expires_at=9999999999")
            reservations.install_holds(db)
            self.assertFalse(db.execute("SELECT indefinite FROM live_orders").fetchone()[0])
