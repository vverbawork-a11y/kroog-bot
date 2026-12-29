"""Promo quote, authorization and redemption use the real SQLite order path."""
import asyncio
from contextlib import closing
import hashlib
import hmac
import json
from pathlib import Path
import tempfile
import time
import unittest
from urllib.parse import urlencode
import uuid

from aiohttp.test_utils import TestClient, TestServer
import config
import database
import promo_recipients
import shop


class PromotionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.old=(database.DB_PATH,config.BOT_TOKEN,config.ADMIN_ID)
        database.DB_PATH=str(Path(self.tmp.name)/"data/kroog.db")
        config.BOT_TOKEN="123456:TEST_ONLY";config.ADMIN_ID=42
        database.init_db();shop.setup();database.set_stock(1,20)
        self.client=TestClient(TestServer(shop.application()));await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        database.DB_PATH,config.BOT_TOKEN,config.ADMIN_ID=self.old
        self.tmp.cleanup()

    def headers(self,user=43,**profile):
        fields={"auth_date":str(int(time.time())),"user":json.dumps({"id":user,"first_name":"Test",**profile})}
        signed="\n".join(f"{key}={fields[key]}" for key in sorted(fields))
        secret=hmac.digest(b"WebAppData",config.BOT_TOKEN.encode(),"sha256")
        fields["hash"]=hmac.new(secret,signed.encode(),"sha256").hexdigest()
        return {"X-Telegram-Init-Data":urlencode(fields)}

    def params(self,**changes):
        return dict(color=1,quantity=1,sleeve=False,label=False,rush=False,contact="@tester",
                    consent_version=shop.CONSENT_VERSION, request_id=str(uuid.uuid4())) | changes

    async def create(self,**changes):
        response=await self.client.post('/api/promos',json=dict(code='FRIENDS_TEST',percent=20)|changes,
                                        headers=self.headers(42))
        self.assertEqual(response.status,200,await response.text())
        return (await response.json())["promos"][0]

    async def quote(self,**changes):
        return await self.client.post('/api/quote',json=self.params(**(dict(promo_code='FRIENDS_TEST') | changes)),headers=self.headers())

    async def place(self,user=43,**changes):
        return await self.client.post('/api/orders',json=self.params(**(dict(promo_code='FRIENDS_TEST') | changes)),headers=self.headers(user))

    def count_uses(self):
        with closing(database.get_connection()) as db:
            return db.execute('SELECT COUNT(*) FROM promotion_uses WHERE released=0').fetchone()[0]

    async def test_only_admin_can_create_list_and_toggle_promos(self):
        for method,path,data in [('get','/api/promos',None),('post','/api/promos',{'code':'NOPE','percent':10}),('post','/api/promos/1',{'active':False})]:
            response=await getattr(self.client,method)(path,json=data,headers=self.headers())
            self.assertEqual(response.status,403)
        response=await self.client.get('/api/promos')
        self.assertEqual(response.status,401)

    async def lookup(self,value,status=200):
        r=await self.client.post('/api/promos/recipient',json={"recipient":value},headers=self.headers(42))
        self.assertEqual(r.status,status,await r.text())
        self.assertIn("no-store",r.headers["Cache-Control"])
        if status==200:
            return await r.json()

    async def test_recipient_lookup_private_exact_and_stable(self):
        await self.client.get('/api/catalog',headers=self.headers(43,username="BuyerOne"))
        for user,status in ((None,401),(43,403)):
            r=await self.client.post('/api/promos/recipient',json={"recipient":"@buyerone"},
                                     headers=self.headers(user) if user else {})
            self.assertEqual(r.status,status)
        match=await self.lookup(" @BUYERone ")
        self.assertEqual(match["key"],"43")
        for value in ("buyerone","https://t.me/BuyerOne","ID 43","43"):
            self.assertEqual((await self.lookup(value))["key"],"43")
        for value in ("@!", "0", "", None, "  ", "user@", "+7 999 123-45"):
            await self.lookup(value,400)
        for data,status in (({"recipient":"@buyerone"},409),({"recipient":"@buyerone","recipient_key":"44"},409),
                            ({"recipient_key":"43"},400),({"recipient":"@nonehere"},409)):
            r=await self.client.post('/api/promos',headers=self.headers(42),
                                     json=dict(code="FRIENDS_TEST",percent=15)|data)
            self.assertEqual(r.status,status)
        await self.create(recipient="@buyerone",recipient_key=match["key"])
        await self.client.get('/api/catalog',headers=self.headers(43,username="NewName"))
        self.assertEqual((await self.lookup("@buyerone"))["pending"],"username")
        await self.client.get('/api/catalog',headers=self.headers(44,username="BuyerOne"))
        self.assertEqual((await self.lookup("buyerone"))["key"],"44")
        for user,expected in ((43,["FRIENDS_TEST"]),(44,[])):
            r=await self.client.get('/api/promo-codes',headers=self.headers(user))
            self.assertEqual([x["code"] for x in (await r.json())["codes"]],expected)
        self.assertEqual((await self.place(44)).status,400)
        self.assertEqual((await self.place(43)).status,201)
        codes=await self.client.get('/api/promo-codes',headers=self.headers(43))
        self.assertEqual((await codes.json())["codes"],[])

    async def test_recipient_phone_never_falls_back_to_telegram_id(self):
        self.assertEqual((await self.lookup("89991234567"))["pending"],"phone")
        await self.place(43,promo_code="",extra_contact="+7 (999) 123-45-67",contact="@editable")
        self.assertEqual((await self.lookup("@editable"))["pending"],"username")
        for phone in ("+7 999 123 45 67","8 (999) 123-45-67","999 123 45 67","9991234567","+7 999 123‑45‑67"):
            hit=await self.lookup(phone)
            self.assertEqual(hit["key"],"43")
            self.assertIn("заказ K-AAAB",hit["label"])
        p=await self.create(recipient="79991234567",recipient_key=hit["key"])
        self.assertEqual(p["user_id"],43)
        self.assertNotIn("9991234567",json.dumps(p))
        await self.place(44,promo_code="",extra_contact="89991234567")
        await self.lookup("79991234567",400)
        r=await self.client.post("/api/promos",headers=self.headers(42),
             json=dict(code="AMBIGUOUS",percent=10,recipient="79991234567",recipient_key="43"))
        self.assertEqual(r.status,400)

    async def test_legacy_username_requires_live_telegram_confirmation(self):
        from unittest.mock import AsyncMock
        from types import SimpleNamespace
        await self.place(43,promo_code="",contact="@oldbuyer")
        bot=SimpleNamespace(get_chat=AsyncMock(return_value=SimpleNamespace(id=43,username="different")))
        async with TestClient(TestServer(shop.application(bot))) as app:
            async def find():
                return await app.post("/api/promos/recipient",headers=self.headers(42),json={"recipient":"@oldBuyer"})
            self.assertEqual((await (await find()).json())["pending"],"username")
            bot.get_chat.return_value.username="OldBuyer"
            self.assertEqual((await (await find()).json())["key"],"43")
            bot.get_chat.assert_called_with(chat_id=43)

    async def test_future_username_is_private_and_claimed_once_on_signed_login(self):
        from unittest.mock import AsyncMock
        from types import SimpleNamespace
        match=await self.lookup("https://t.me/FutureUser/")
        self.assertEqual(match["pending"],"username")
        self.assertEqual((await self.lookup("@futureuser"))["key"],match["key"])
        r=await self.client.post('/api/promos',headers=self.headers(42),
            json=dict(code="MISMATCH",percent=15,recipient="@otheruser",recipient_key=match["key"]))
        self.assertEqual(r.status,409)
        code=await self.create(recipient="@futureuser",recipient_key=match["key"])
        self.assertEqual(code["pending"],"username")
        self.assertNotIn("recipient_claim",code)
        self.assertIsNotNone(code["expires_at"])
        self.assertEqual((await self.quote()).status,400)
        async def wallet(uid,name,path="promo-codes"):
            r=await self.client.get('/api/'+path,headers=self.headers(uid,username=name))
            return [x["code"] for x in (await r.json())["codes"]]
        self.assertEqual(await wallet(43,"future"),[])
        self.assertEqual(await wallet(44,"FUTUREUSER","profile"),["FRIENDS_TEST"])
        self.assertEqual(await wallet(43,"futureuser","catalog"),[])
        self.assertEqual(await wallet(44,"renamed"),["FRIENDS_TEST"])
        bot=SimpleNamespace(send_message=AsyncMock())
        await promo_recipients.notify_claimed(bot)
        await promo_recipients.notify_claimed(bot)
        bot.send_message.assert_awaited_once()
        self.assertEqual(bot.send_message.await_args.args[0],44)
        self.assertEqual((await self.place(44)).status,201)

    async def test_contact_claim_requires_matching_private_telegram_owner(self):
        from types import SimpleNamespace as Obj
        from datetime import datetime,timezone
        hit=await self.lookup("9991234567")
        self.assertEqual(hit["pending"],"phone")
        self.assertEqual((await self.lookup("ID 9991234567"))["key"],"9991234567")
        await self.create(recipient="+79991234567",recipient_key=hit["key"])
        msg=Obj(from_user=Obj(id=43),chat=Obj(id=43,type="private"),date=datetime.now(timezone.utc),
                contact=Obj(user_id=44,phone_number="79991234567"),forward_origin=None)
        self.assertEqual((await self.quote()).status,400)
        with closing(database.get_connection()) as db,db:
            self.assertNotIn("9991234567",str(dict(db.execute("SELECT * FROM promotions").fetchone())))
            check=lambda:promo_recipients.accept_contact(db,msg)
            self.assertEqual(check(),0)
            msg.contact.user_id=43
            msg.forward_origin=True
            self.assertEqual(check(),0)
            msg.forward_origin=None
            msg.chat.type="group"
            self.assertEqual(check(),0)
            msg.chat.type="private"
            msg.contact.phone_number="79991234568"
            self.assertEqual(check(),0)
            msg.contact.phone_number="79991234567"
            self.assertEqual(check(),1)
            self.assertEqual(check(),0)
        self.assertEqual((await self.quote()).status,200)
        self.assertEqual((await self.place(44)).status,400)

    async def test_personal_telegram_delivery_only_after_creation(self):
        from unittest.mock import AsyncMock
        from types import SimpleNamespace
        bot=SimpleNamespace(send_message=AsyncMock())
        async with TestClient(TestServer(shop.application(bot))) as app:
            async def post(path,body):
                return await app.post("/api/promos"+path,headers=self.headers(42),json=body)
            hit=await post("/recipient",{"recipient":"123456789"})
            recipient=(await hit.json())["key"]
            public=await post("",dict(code="PUBLIC",percent=7))
            self.assertNotIn("telegram_sent",await public.json())
            bot.send_message.assert_not_called()
            body=dict(code="PERSONAL",percent=23,recipient="123456789",recipient_key=recipient)
            result=await (await post("",body)).json()
            self.assertTrue(result["telegram_sent"])
            self.assertEqual(bot.send_message.await_args.args[0],123456789)
            self.assertIn("PERSONAL",bot.send_message.await_args.args[1])
            self.assertIn("23%",bot.send_message.await_args.args[1])
            self.assertEqual((await post("",body)).status,409)
            await post("/"+str(result["promos"][0]["id"]),{"active":False})
            bot.send_message.assert_awaited_once()
            bot.send_message.side_effect=TimeoutError()
            failed=await post("",body|{"code":"SECOND"})
            self.assertFalse((await failed.json())["telegram_sent"])
            wallet=await app.get("/api/promo-codes",headers=self.headers(123456789))
            self.assertEqual([x["code"] for x in (await wallet.json())["codes"]],["SECOND","PUBLIC"])

    async def test_unbound_promos_visible_until_redeemed(self):
        await self.create(percent=50,max_uses=1)
        await self.create(code="MINE",percent=10,user_id=43)
        await self.create(code="REPEAT",percent=20,returning_only=True)
        async def codes(uid,endpoint="promo-codes"):
            result=await self.client.get('/api/'+endpoint,headers=self.headers(uid))
            return [(c["code"],c["personal"]) for c in (await result.json())["codes"]]
        for endpoint in ("profile","catalog","promo-codes"):
            self.assertEqual(await codes(43,endpoint),[("FRIENDS_TEST",False),("MINE",True)])
            self.assertEqual(await codes(44,endpoint),[("FRIENDS_TEST",False)])
        self.assertEqual((await self.place(44)).status,201)
        self.assertEqual(await codes(43),[("MINE",True)])
        self.assertEqual(await codes(44),[("REPEAT",False)])

    async def test_only_admin_can_delete_promos(self):
        promo = await self.create()
        for user in (43,):
            response = await self.client.post(
                f'/api/promos/{promo["id"]}', json={"delete": True},
                headers=self.headers(user))
            self.assertEqual(response.status, 403)
        response = await self.client.post(
            f'/api/promos/{promo["id"]}', json={"delete": True})
        self.assertEqual(response.status, 401)
        visible = await self.client.get('/api/promos',headers=self.headers(42))
        self.assertEqual(len((await visible.json())['promos']),1)

    async def test_delete_is_distinct_from_toggling_and_frees_name(self):
        promo = await self.create()
        pid = promo["id"]
        # Toggling off remains reversible.
        off = await self.client.post(
            f'/api/promos/{pid}',json={"active": False},headers=self.headers(42))
        self.assertEqual(off.status,200)
        self.assertFalse((await off.json())["promos"][0]["active"])
        on = await self.client.post(
            f'/api/promos/{pid}',json={"active": True},headers=self.headers(42))
        self.assertEqual(on.status,200)
        self.assertTrue((await on.json())["promos"][0]["active"])
        for malformed in ({"delete": False},{"delete": True,"active": True},{}):
            invalid = await self.client.post(
                f'/api/promos/{pid}',json=malformed,headers=self.headers(42))
            self.assertEqual(invalid.status,400)
        response = await self.client.post(
            f'/api/promos/{pid}',json={"delete": True},headers=self.headers(42))
        self.assertEqual(response.status,200)
        self.assertEqual((await response.json())["promos"],[])
        self.assertEqual((await self.quote()).status,400)
        # It is deleted, not merely paused: activation is no longer possible.
        again = await self.client.post(
            f'/api/promos/{pid}',json={"active": True},headers=self.headers(42))
        self.assertEqual(again.status,404)
        missing = await self.client.post(
            f'/api/promos/{pid}',json={"delete": True},headers=self.headers(42))
        self.assertEqual(missing.status,404)
        fresh = await self.create()
        self.assertNotEqual(fresh["id"],pid)
        self.assertEqual(fresh["code"],"FRIENDS_TEST")

    async def test_delete_used_promo_keeps_order_and_usage_history(self):
        promo = await self.create()
        created = await self.place()
        self.assertEqual(created.status,201,await created.text())
        order_id = (await created.json())['id']
        self.assertEqual(self.count_uses(),1)
        response = await self.client.post(
            f'/api/promos/{promo["id"]}',json={"delete": True},
            headers=self.headers(42))
        self.assertEqual(response.status,200)
        self.assertEqual((await response.json())['promos'],[])
        with closing(database.get_connection()) as db:
            row = db.execute(
                'SELECT * FROM promotion_uses WHERE order_id=?',(order_id,)
            ).fetchone()
            self.assertEqual(row['promo_id'],promo['id'])
            archived = db.execute(
                'SELECT active, deleted_at, code FROM promotions WHERE id=?',
                (promo['id'],)).fetchone()
            self.assertEqual(archived['active'],0)
            self.assertIsNotNone(archived['deleted_at'])
            self.assertTrue(archived['code'].startswith('~deleted:'))
        saved = await self.client.get(
            f'/api/orders/{order_id}',headers=self.headers(42))
        self.assertEqual((await saved.json())['promo_code'],'FRIENDS_TEST')
        self.assertEqual((await saved.json())['total'],4000)

    async def test_quote_applies_one_code_without_reserving_anything(self):
        await self.create()
        response=await self.quote(promo_code=' friends_test ')
        self.assertEqual(response.status,200,await response.text())
        quote=await response.json()
        self.assertEqual(quote['total'],4000)
        self.assertEqual(quote['promo_code'],'FRIENDS_TEST')
        self.assertEqual(self.count_uses(),0)
        self.assertEqual(database.get_color(1)['stock'],20)

    async def test_order_discount_is_persisted_and_retry_does_not_consume_again(self):
        await self.create(max_uses=1)
        token=str(uuid.uuid4())
        first=await self.place(request_id=token)
        self.assertEqual(first.status,201,await first.text())
        order_id=(await first.json())['id']
        retried=await self.place(request_id=token)
        self.assertEqual(retried.status,200)
        self.assertEqual((await retried.json())['id'],order_id)
        self.assertEqual(self.count_uses(),1)
        self.assertEqual(database.get_color(1)['stock'],19)
        response=await self.client.get(f'/api/orders/{order_id}',headers=self.headers(42))
        saved=await response.json()
        self.assertEqual(saved['total'],4000)
        self.assertEqual(saved['promo_percent'],20)
        self.assertTrue(saved['promo_applied'])

    async def test_one_use_per_person_is_enforced(self):
        await self.create()
        self.assertEqual((await self.place()).status,201)
        again=await self.place()
        self.assertEqual(again.status,400)
        self.assertIn('уже использовали',await again.text())
        self.assertEqual(self.count_uses(),1)

    async def test_concurrent_orders_cannot_exceed_global_limit(self):
        await self.create(max_uses=1)
        responses=await asyncio.gather(self.place(user=43),self.place(user=44))
        self.assertEqual(sorted(r.status for r in responses),[201,400])
        self.assertEqual(self.count_uses(),1)
        self.assertEqual(database.get_color(1)['stock'],19)

    async def test_code_expired_between_quote_and_order_does_not_reserve_stock(self):
        await self.create(expires_at=int(time.time())+60)
        self.assertEqual((await self.quote()).status,200)
        with closing(database.get_connection()) as db,db:
            db.execute('UPDATE promotions SET expires_at=?',(int(time.time())-1,))
        response=await self.place()
        self.assertEqual(response.status,400)
        self.assertIn('истёк',await response.text())
        self.assertEqual(database.get_color(1)['stock'],20)
        self.assertEqual(self.count_uses(),0)

    async def test_paused_code_is_rejected_at_checkout_and_can_be_enabled(self):
        promo=await self.create()
        await self.client.post(f'/api/promos/{promo["id"]}',json={'active':False},headers=self.headers(42))
        self.assertEqual((await self.place()).status,400)
        await self.client.post(f'/api/promos/{promo["id"]}',json={'active':True},headers=self.headers(42))
        self.assertEqual((await self.quote()).status,200)

    async def test_personal_code_only_works_for_its_recipient(self):
        await self.create(user_id=44)
        self.assertEqual((await self.quote()).status,400)
        response=await self.place(user=44)
        self.assertEqual(response.status,201,await response.text())

    async def test_repeat_order_code_requires_a_previous_non_cancelled_order(self):
        await self.create(returning_only=True)
        self.assertEqual((await self.quote()).status,400)
        regular=await self.place(promo_code='')
        self.assertEqual(regular.status,201)
        self.assertEqual((await self.quote()).status,200)
        order_id=(await regular.json())['id']
        await self.client.post(f'/api/orders/{order_id}/cancel',headers=self.headers(42))
        self.assertEqual((await self.quote()).status,400)

    async def test_cancellation_releases_usage_once_and_keeps_order_history(self):
        await self.create(max_uses=1)
        created=await self.place();order_id=(await created.json())['id']
        for _ in range(2):
            response=await self.client.post(f'/api/orders/{order_id}/cancel',headers=self.headers(42))
            self.assertEqual(response.status,200)
        self.assertEqual(database.get_color(1)['stock'],20)
        self.assertEqual(self.count_uses(),0)
        response=await self.client.get(f'/api/orders/{order_id}',headers=self.headers(42))
        self.assertEqual((await response.json())['total'],4000)
        self.assertEqual((await self.place()).status,201)

    async def test_quantity_discount_and_promo_are_not_stacked(self):
        await self.create(percent=10)
        response=await self.quote(quantity=10)
        quote=await response.json()
        self.assertEqual(quote['volume_percent'],5)
        self.assertEqual(quote['percent'],10)
        self.assertEqual(quote['total'],45000)

    async def test_better_quantity_discount_does_not_consume_weaker_promo(self):
        await self.create(percent=3)
        response=await self.place(quantity=10)
        self.assertEqual(response.status,201)
        order_id=(await response.json())['id']
        saved=await self.client.get(f'/api/orders/{order_id}',headers=self.headers(42))
        data=await saved.json()
        self.assertEqual(data['total'],47500)
        self.assertFalse(data['promo_applied'])
        self.assertEqual(self.count_uses(),0)

    async def test_hundred_percent_code_has_zero_total(self):
        await self.create(percent=100)
        response=await self.quote()
        self.assertEqual((await response.json())['total'],0)

    async def test_rounding_matches_python_ties_to_even(self):
        await self.create(percent=5)
        response=await self.quote(rush=True)
        data=await response.json()
        self.assertEqual(data['subtotal'],6250)
        self.assertEqual(data['discount_rub'],312)
        self.assertEqual(data['total'],5938)

    async def test_multiple_or_unknown_codes_are_rejected(self):
        await self.create()
        for code in (['FRIENDS_TEST','OTHER'],'FRIENDS_TEST OTHER','UNKNOWN'):
            response=await self.quote(promo_code=code)
            self.assertEqual(response.status,400)
        self.assertEqual(self.count_uses(),0)

    async def test_creation_validates_discount_limit_dates_and_unique_name(self):
        for values in ({'percent':0},{'percent':101},{'percent':True},{'max_uses':0},
                       {'expires_at':int(time.time())-1},{'user_id':-1},{'code':'bad code'}):
            response=await self.client.post('/api/promos',json=dict(code='FRIENDS_TEST',percent=20)|values,headers=self.headers(42))
            self.assertEqual(response.status,400,values)
        await self.create()
        response=await self.client.post('/api/promos',json={'code':'friends_test','percent':20},headers=self.headers(42))
        self.assertEqual(response.status,409)

    async def test_client_cannot_supply_its_own_discount(self):
        response=await self.place(promo_code='',promo_percent=100,total=0)
        self.assertEqual(response.status,201)
        order_id=(await response.json())['id']
        saved=await self.client.get(f'/api/orders/{order_id}',headers=self.headers(42))
        self.assertEqual((await saved.json())['total'],5000)

    async def test_failed_order_does_not_consume_code(self):
        await self.create(max_uses=1)
        response=await self.place(quantity=21)
        self.assertEqual(response.status,409)
        self.assertEqual(self.count_uses(),0)
        self.assertEqual((await self.place()).status,201)



    async def test_private_offer_checkout(self):
        await self.create(user_id=44,percent=50)
        for endpoint in ('profile','catalog'):
            for uid in (43,44):
                result=await self.client.get('/api/'+endpoint,headers=self.headers(uid))
                codes=(await result.json())['codes']
                self.assertEqual([x['percent'] for x in codes],[50] if uid==44 else [])
        self.assertEqual((await self.place(user=43)).status,400)
        self.assertEqual((await self.place(user=44)).status,201)
        result=await self.client.get('/api/profile',headers=self.headers(44))
        self.assertFalse((await result.json())['codes'])
if __name__=='__main__':unittest.main()
