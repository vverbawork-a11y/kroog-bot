"""Delivery access, consent and data minimization tests (isolated SQLite)."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock
from contextlib import closing
from aiohttp import web
import database
import shop


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dbpatch = patch.object(database, "DB_PATH", str(Path(self.temp.name) / "test.db"))
        self.dbpatch.start()
        self.addCleanup(self.dbpatch.stop)
        database.init_db()
        shop.setup()
        with closing(database.get_connection()) as db, db:
            db.execute("INSERT INTO shop_orders(id,user_id,request_id,color_id,quantity,details,paid_at) VALUES(1,111,'test',1,1,'{}',1)")
        self.fields = {"name":"Тестовый Получатель", "phone":"+7 (999) 000-00-00", "city":"Москва", "pickup":"Тестовая улица, 1"}

    def request(self, method="GET", data=None):
        return SimpleNamespace(match_info={"id":"1"}, method=method, json=AsyncMock(return_value=data))

    async def manager(self, method="GET"):
        with patch.object(shop,"admin"):
            return json.loads((await shop.manager_delivery(self.request(method))).text)

    async def customer(self, uid=111, method="GET", data=None):
        with patch.object(shop,"identity",return_value={"id":uid}):
            return json.loads((await shop.customer_delivery(self.request(method,data))).text)

    async def test_access_and_save(self):
        with self.assertRaises(web.HTTPNotFound):
            await self.customer()
        self.assertTrue((await self.manager("POST"))["requested"])
        with self.assertRaises(web.HTTPNotFound):
            await self.customer(uid=222)
        with self.assertRaises(web.HTTPBadRequest):
            await self.customer(method="POST",data=self.fields)
        bad = dict(self.fields,phone="123",consent_version=shop.DELIVERY_CONSENT)
        with self.assertRaises(web.HTTPBadRequest):
            await self.customer(method="POST",data=bad)
        valid = dict(self.fields,consent_version=shop.DELIVERY_CONSENT)
        self.assertEqual((await self.customer(method="POST",data=valid))["fields"],self.fields)
        self.assertEqual((await self.manager())["fields"],self.fields)
        with closing(database.get_connection()) as db, db:
            self.assertEqual(db.execute("SELECT details FROM shop_orders WHERE id=1").fetchone()[0],"{}")
            db.execute("UPDATE shop_orders SET completed_at=1 WHERE id=1")
        with self.assertRaises(web.HTTPConflict):
            await self.customer(method="POST",data=valid)
        self.assertTrue((await self.customer())["readonly"])
        with closing(database.get_connection()) as db, db:
            row=db.execute("SELECT * FROM shop_orders WHERE id=1").fetchone()
            shop.erase_delivery(db,row,2,"test")
            self.assertIsNone(db.execute("SELECT * FROM shop_delivery WHERE order_id=1").fetchone())

    async def test_private_inbox_and_minimal_signals(self):
        bot=AsyncMock()
        await self.manager("POST")
        with patch.object(shop.config,"ADMIN_ID",999), patch.object(shop.config,"MINIAPP_URL","https://example.org/?order=secret"):
            await shop.notify_once(bot)
            self.assertEqual(bot.send_message.await_count,1)
            self.assertEqual(bot.send_message.call_args.args[0],999)
            with closing(database.get_connection()) as db, db:
                self.assertFalse(shop.profiles.enabled(db,111))
                self.assertFalse(shop.profiles.notices(db,222))
                self.assertIn("delivery",[n["kind"] for n in shop.profiles.notices(db,111)])
                shop.profiles.save(db,111,{"updates":True})
            await self.manager("POST")
            await shop.notify_once(bot)
            self.assertEqual(bot.send_message.call_args.args[0],111)
            await self.customer(method="POST",data=dict(self.fields,consent_version=shop.DELIVERY_CONSENT))
            await shop.notify_once(bot)
            self.assertEqual(bot.send_message.await_count,3)
            for call in bot.send_message.call_args_list:
                self.assertEqual(call.args[1],"В «Круге» есть обновления.")
                link=call.kwargs["reply_markup"].inline_keyboard[0][0].web_app.url
                self.assertEqual(link,"https://example.org/?updates="+("warehouse" if call.args[0]==999 else "profile"))
            with patch.object(shop,"admin"):
                result=json.loads((await shop.manager_orders(SimpleNamespace(query={}))).text)
                self.assertIn("address",[n["kind"] for n in result["notices"]])
                self.assertNotIn(self.fields["name"],str(result))

    async def test_unpaid_cannot_request(self):
        with closing(database.get_connection()) as db, db:
            db.execute("UPDATE shop_orders SET paid_at=NULL WHERE id=1")
        with self.assertRaises(web.HTTPConflict):
            await self.manager("POST")

    async def test_payment_queues_delivery_once(self):
        with closing(database.get_connection()) as db, db:
            db.execute("UPDATE shop_orders SET paid_at=NULL WHERE id=1")
        with patch.object(shop,"admin"):
            await shop.mark_paid(self.request("POST"))
            await shop.mark_paid(self.request("POST"))
        d=await self.manager()
        self.assertTrue(d["requested"])
        self.assertFalse(d["sent"])
        with closing(database.get_connection()) as db:
            row=db.execute("SELECT request_rev FROM shop_delivery WHERE order_id=1").fetchone()
            self.assertEqual(row["request_rev"],1)

    async def test_pickup_and_review_reward(self):
        import base64, io
        from PIL import Image
        image=io.BytesIO()
        Image.new("RGB",(30,30)).save(image,"JPEG")
        bot=AsyncMock()
        with closing(database.get_connection()) as db, db:
            shop.profiles.save(db,111,{"updates":True})
        with patch.object(shop.config,"MINIAPP_URL","https://example.org/"), patch.object(shop.config,"ADMIN_ID",999), patch.object(shop,"admin"):
            await self.manager("POST")
            await shop.set_pickup(self.request("POST",{"pickup":True}))
            with closing(database.get_connection()) as db:
                self.assertFalse(db.execute("SELECT * FROM shop_delivery").fetchall())
            await shop.complete_order(self.request("POST"))
            await shop.complete_order(self.request("POST"))
            await shop.review_notifications(bot)
            self.assertEqual(bot.send_message.call_args.args[0],111)
            with patch.object(shop,"identity",return_value={"id":222}), self.assertRaises(web.HTTPNotFound):
                await shop.review_form(self.request())
            data=dict(name="Тест",body="Хорошо",rating=4,publish=True,photos=[base64.b64encode(image.getvalue()).decode()])
            with patch.object(shop,"identity",return_value={"id":111}):
                with self.assertRaises(web.HTTPBadRequest):
                    await shop.review_form(self.request("POST",dict(data,body="x"*201)))
                for _ in range(2):
                    await shop.review_form(self.request("POST",data))
            public=SimpleNamespace(query={})
            self.assertFalse(json.loads((await shop.review_list(public)).text)["items"])
            await shop.review_notifications(bot)
            self.assertEqual(bot.send_message.call_args.args[0],999)
            for _ in range(2):
                await shop.moderate_review(self.request("POST",{"decision":"published"}))
                await shop.review_notifications(bot)
            self.assertEqual(bot.send_message.await_count,3)
            self.assertEqual(bot.send_message.call_args.args[0],111)
            item=json.loads((await shop.review_list(public)).text)["items"][0]
            self.assertNotIn("order_id",item)
            self.assertEqual(len(item["photos"]),1)
            with closing(database.get_connection()) as db:
                rows=db.execute("SELECT user_id,percent,max_uses,code FROM promotions").fetchall()
                self.assertEqual(len(rows),1)
                self.assertEqual(tuple(rows[0][:3]),(111,5,1))
                self.assertNotIn(rows[0][3],str(bot.send_message.call_args_list))
                self.assertEqual(shop.profiles.active_codes(db,111)[0]["code"],rows[0][3])
                for call in bot.send_message.call_args_list:
                    self.assertEqual(call.args[1],"В «Круге» есть обновления.")
                    self.assertNotIn("review=",str(call))

    async def test_profile_privacy_stages_and_notifications(self):
        import profiles
        bot=AsyncMock()
        with closing(database.get_connection()) as db, db:
            profiles.setup(db)
            profiles.save(db,111,{"name":"Тест","updates":False})
            self.assertEqual(profiles.read(db,{"id":111},100)["name"],"Тест")
            self.assertFalse(profiles.read(db,{"id":222},100)["orders"])
        with patch.object(shop,"admin"):
            await shop.advance_order(self.request("POST",{"stage":"production"}))
            await shop.set_pickup(self.request("POST",{"pickup":True}))
            with self.assertRaises(web.HTTPConflict):
                await shop.advance_order(self.request("POST",{"stage":"sent"}))
            with closing(database.get_connection()) as db, db:
                profiles.save(db,111,{"name":"","updates":True})
            await shop.advance_order(self.request("POST",{"stage":"ready"}))
            await profiles.notify(bot)
            await profiles.notify(bot)
            bot.send_message.assert_awaited_once()
            self.assertEqual(bot.send_message.call_args.args[1],"В «Круге» есть обновления.")
            with closing(database.get_connection()) as db:
                view=profiles.read(db,{"id":111,"first_name":"Имя"},100)
                self.assertEqual(view["name"],"Имя")
                self.assertEqual(view["orders"][0]["stage"],"ready")
                self.assertEqual(view["count"],1)

    async def test_profile_active_codes_and_limits(self):
        import profiles
        for rpm,minutes in ((33,16),(45,11)):
            self.assertEqual(profiles.durations({"duration_a":str(minutes)},rpm),[str(minutes),None])
            with self.assertRaises(web.HTTPBadRequest):
                profiles.durations({"duration_b":f"{minutes}:01"},rpm)
        with closing(database.get_connection()) as db, db:
            for uid in (111,222):
                shop.promotions.create(db,dict(code=f"TEST{uid}",percent=5,user_id=uid,max_uses=1))
            self.assertEqual([p["code"] for p in profiles.read(db,{"id":111},20)["codes"]],["TEST111"])
            db.execute("UPDATE promotions SET active=0")
            self.assertFalse(profiles.read(db,{"id":111},20)["codes"])

    async def test_real_pickup(self):
        import sheets_sync as sync
        from profiles import stage
        with closing(database.get_connection()) as db, db:
            for i in range(2,13):
                db.execute("INSERT INTO shop_orders(id,user_id,request_id,color_id,quantity,details) VALUES(?,111,?,1,1,?)",
                           (i,str(i),json.dumps(dict(total=3000,subtotal=6000))))
            db.execute("UPDATE shop_orders SET created_at='2026-12-14 19:45:20',cancelled=1,cancel_reason='expired' WHERE id=12")
            db.execute("UPDATE colors SET stock=5 WHERE id=1")
        shop.setup()
        shop.setup()
        with closing(database.get_connection()) as db, db:
            row,=db.execute("SELECT * FROM live_orders")
            self.assertEqual((row['display_no'],stage(db,row),row['pickup']),(1,'ready',1))
            self.assertEqual(db.execute('SELECT stock FROM colors WHERE id=1').fetchone()[0],4)
            legacy=[[str(i),1] for i in range(1,13)]
            legacy[-1][1]=sync.sheet_date(row['created_at'])
            orders=[dict(row,id=1)]
            updates=sync.reconcile(orders,legacy,[1,2,3],11)
            self.assertEqual(updates[0]['values'][0][5],'Оплачен')
            self.assertEqual(updates[0]['values'][11][0],'')
            db.execute("INSERT INTO shop_orders(user_id,request_id,color_id,quantity,details) VALUES(111,'next',1,1,'{}')")
            self.assertEqual(db.execute('SELECT display_no FROM live_orders WHERE id=13').fetchone()[0],2)
        req=self.request("POST")
        req.match_info['id']='12'
        bot=AsyncMock()
        with closing(database.get_connection()) as db, db:
            shop.profiles.save(db,111,{"updates":True})
        with patch.object(shop,"admin"), patch.object(shop.config,'MINIAPP_URL','https://example.org'):
            await shop.review_notifications(bot)
            bot.send_message.assert_not_called()
            for _ in range(2):
                await shop.complete_order(req)
                await shop.review_notifications(bot)
            bot.send_message.assert_awaited_once()
            self.assertNotIn('выполнен',bot.send_message.call_args.args[1])

    async def test_one_review_per_buyer_and_delete(self):
        def req(i,data=None):
            r=self.request("POST" if data else "GET",data)
            r.match_info["id"]=str(i)
            return r
        with closing(database.get_connection()) as db, db:
            for i in [2,3]:
                db.execute("INSERT INTO shop_orders(id,user_id,request_id,color_id,quantity,details,paid_at) VALUES(?,111,?,1,1,'{}',1)",(i,str(i)))
        with patch.object(shop,"admin"),patch.object(shop,"identity",return_value={"id":111}):
            for i in [1,2]:
                await shop.complete_order(req(i))
            data=dict(name="Тест",body="Спасибо",rating=5,publish=True)
            await shop.review_form(req(2,data))
            with self.assertRaises(web.HTTPNotFound):
                await shop.review_form(req(1,data))
            await shop.moderate_review(req(2,dict(decision="published")))
            public=SimpleNamespace(query={})
            item=json.loads((await shop.review_list(public)).text)["items"][0]
            self.assertEqual(item["number"],2)
            self.assertGreater(item["submitted"],0)
            await shop.moderate_review(req(2,dict(decision="delete")))
            self.assertFalse(json.loads((await shop.review_list(public)).text)["items"])
            await shop.complete_order(req(3))
            with closing(database.get_connection()) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reviews").fetchone()[0],1)
                self.assertEqual(db.execute("SELECT active FROM promotions").fetchone()[0],1)

    async def test_hidden_order(self):
        import sheets_sync as sync
        with closing(database.get_connection()) as db, db:
            db.execute("UPDATE colors SET stock=4 WHERE id=1")
        req=self.request("POST",dict(number=1,restock=True,stage="paid"))
        with patch.object(shop,"identity",return_value={"id":111}),patch.object(shop.config,"ADMIN_ID",222):
            with self.assertRaises(web.HTTPForbidden):
                await shop.hide_order(req)
        with patch.object(shop,"admin"):
            await shop.hide_order(req)
            with self.assertRaises(web.HTTPNotFound):
                await shop.hide_order(req)
        shop.setup()
        with closing(database.get_connection()) as db:
            self.assertFalse(db.execute("SELECT id FROM live_orders").fetchall())
            self.assertEqual(db.execute("SELECT stock FROM colors WHERE id=1").fetchone()[0],5)
        self.assertEqual(len(sync.hide_updates([["1",10],["2",10]],{"1":10})),3)
        self.assertFalse(sync.hide_updates([["1",11]],{"1":10}))
