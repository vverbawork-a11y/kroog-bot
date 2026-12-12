"""Retention and completion regression tests against temporary SQLite only."""
import time
import json
import unittest
from contextlib import closing
import database
import shop
import artwork
import test_miniapp as fixtures

class PrivacyRetentionTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=fixtures.MiniAppOrderTests.asyncSetUp
    asyncTearDown=fixtures.MiniAppOrderTests.asyncTearDown
    headers=fixtures.MiniAppOrderTests.headers
    params=fixtures.MiniAppOrderTests.params

    async def create(self):
        response=await self.client.post("/api/orders",json=self.params()|{"quantity":1},headers=self.headers(43))
        self.assertEqual(response.status,201,await response.text())
        return (await response.json())["id"]

    async def test_completion_and_retention_keep_financial_and_stock(self):
        oid=await self.create()
        self.assertEqual((await self.client.post(f"/api/orders/{oid}/complete",json={},headers=self.headers(43))).status,403)
        self.assertEqual((await self.client.post(f"/api/orders/{oid}/complete",json={},headers=self.headers(42))).status,409)
        await self.client.post(f"/api/orders/{oid}/paid",json={},headers=self.headers(42))
        for _ in range(2):
            self.assertEqual((await self.client.post(f"/api/orders/{oid}/complete",json={},headers=self.headers(42))).status,200)
        self.assertEqual((await self.client.post(f"/api/orders/{oid}/cancel",json={},headers=self.headers(42))).status,409)
        now=int(time.time())
        with closing(database.get_connection()) as db,db:
            db.execute("UPDATE shop_orders SET completed_at=? WHERE id=?",(now-31*shop.DAY,oid))
            row=db.execute("SELECT * FROM shop_orders WHERE id=?",(oid,)).fetchone()
            details=json.loads(row["details"]);total=details["total"]
            details["audio_link"]="https://example.com/private";details["files"]={"label_a":{"name":"private.pdf"}}
            db.execute("UPDATE shop_orders SET details=? WHERE id=?",(json.dumps(details),oid))
        folder=artwork.directory()/str(oid);folder.mkdir();(folder/"label_a.pdf").write_bytes(b"test")
        shop.sweep_privacy(now)
        self.assertFalse(folder.exists())
        with closing(database.get_connection()) as db,db:
            row=db.execute("SELECT * FROM shop_orders WHERE id=?",(oid,)).fetchone()
            self.assertEqual(json.loads(row["details"])["contact"],"@client")
            self.assertNotIn("files",json.loads(row["details"]))
            db.execute("UPDATE shop_orders SET completed_at=? WHERE id=?",(shop.three_years_ago(now)-1,oid))
        shop.sweep_privacy(now);shop.sweep_privacy(now)
        with closing(database.get_connection()) as db:
            row=db.execute("SELECT * FROM shop_orders WHERE id=?",(oid,)).fetchone()
            self.assertEqual(row["user_id"],-oid)
            self.assertEqual(json.loads(row["details"])["total"],total)
            self.assertNotIn("contact",json.loads(row["details"]))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM privacy_events WHERE kind='order'").fetchone()[0],2)
        self.assertEqual(database.get_color(1)["stock"],4)
        self.assertEqual((await self.client.get("/api/privacy/journal",headers=self.headers(43))).status,403)

    async def test_cancelled_and_hold_and_active_order(self):
        cancelled=await self.create();active=await self.create()
        await self.client.post(f"/api/orders/{cancelled}/cancel",json={},headers=self.headers(42))
        now=int(time.time())
        with closing(database.get_connection()) as db,db:
            db.execute("UPDATE shop_orders SET cancelled_at=? WHERE id=?",(now-31*shop.DAY,cancelled))
        await self.client.post(f"/api/orders/{cancelled}/privacy",json={"action":"hold"},headers=self.headers(42))
        shop.sweep_privacy(now)
        with closing(database.get_connection()) as db:
            self.assertEqual(db.execute("SELECT user_id FROM shop_orders WHERE id=?",(cancelled,)).fetchone()[0],43)
        await self.client.post(f"/api/orders/{cancelled}/privacy",json={"action":"unhold"},headers=self.headers(42))
        shop.sweep_privacy(now)
        with closing(database.get_connection()) as db:
            self.assertEqual(db.execute("SELECT user_id FROM shop_orders WHERE id=?",(cancelled,)).fetchone()[0],-cancelled)
            self.assertEqual(db.execute("SELECT user_id FROM shop_orders WHERE id=?",(active,)).fetchone()[0],43)
        self.assertEqual(database.get_color(1)["stock"],4)

    async def test_inquiry_and_rate_limit_retention(self):
        now=int(time.time())
        with closing(database.get_connection()) as db,db:
            db.execute("INSERT INTO shop_inquiries(user_id,color_id,contact,request_id,created_at) VALUES(43,1,'@client','old',datetime(?,'unixepoch'))",(now-91*shop.DAY,))
            db.execute("INSERT INTO api_limits VALUES(43,'test',?,1)",(now-2*shop.DAY,))
        shop.sweep_privacy(now)
        shop.sweep_privacy(now+shop.DAY)
        with closing(database.get_connection()) as db:
            row=db.execute("SELECT * FROM shop_inquiries").fetchone()
            self.assertEqual(row["contact"],"")
            self.assertLess(row["user_id"],0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM api_limits WHERE bucket='test'").fetchone()[0],0)
