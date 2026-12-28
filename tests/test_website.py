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

    async def open_shop(self,secret=None):
        server = TestClient(TestServer(shop.application(website=website.storefront(secret or secrets.token_bytes(32)))))
        await server.start_server()
        self.addAsyncCleanup(server.close)
        page = await server.get("/")
        html = await page.text()
        self.assertNotIn("telegram.org", html)
        self.assertEqual(html.count('type="email"'), 3)
        self.assertIn('id="loginEmail" type="email"', html)
        self.assertIn('id="profileLogin"', html)
        self.assertNotIn('Один релиз на всех цветах', html)
        cookie = page.cookies[website.COOKIE]
        self.assertTrue(cookie["secure"] and cookie["httponly"])
        return server, {"Origin":"https://kroogvinyl.ru","Cookie":cookie.OutputString(attrs=[])}

    async def verify(self,server,h,email):
        from unittest.mock import patch
        with patch("verification.send") as mail:
            r=await server.post("/api/email/send",headers=h,json={"contact":email})
            self.assertEqual(r.status,200,await r.text())
            payload={"contact":email,"code":mail.call_args.args[1]}
        r=await server.post("/api/email/check",headers=h,json=payload)
        self.assertEqual(r.status,200,await r.text())
        h["Cookie"]+="; "+r.cookies["__Host-buyer"].OutputString(attrs=[])
        replay=await server.post("/api/email/check",headers=h,json=payload)
        self.assertEqual(replay.status,400)

    async def test_smtp_setup_from_admin_mini_app(self):
        import verification
        import smtplib
        from unittest.mock import patch
        server,h=await self.open_shop()
        path="/api/mail/setup"
        self.assertEqual((await server.post(path,headers=h,json={})).status,404)
        self.assertEqual((await self.client.post(path,headers=self.headers(43),json={})).status,403)
        settings=dict(KROOG_WEB_SECRET="x"*32,KROOG_SMTP_USER="test@example.org",
                      KROOG_SMTP_HOST="mail.invalid",KROOG_SMTP_PASSWORD="old")
        with patch.dict("os.environ",settings),patch("verification.smtplib.SMTP_SSL") as smtp,patch("verification.mail_ready",None):
            connection=smtp.return_value.__enter__.return_value
            async def submit(body):
                return await self.client.post(path,headers=self.headers(42),json=body)
            connection.login.side_effect=smtplib.SMTPAuthenticationError(535,b"denied")
            self.assertEqual((await submit({})).status,409)
            self.assertFalse(verification.mail_ready)
            connection.login.side_effect=None
            r=await submit({"password":"new-mail-value"})
            self.assertEqual(r.status,200,await r.text())
            self.assertTrue(verification.mail_ready)
            self.assertNotIn("new-mail-value",await r.text())
            self.assertNotIn(b"new-mail-value",verification.mail_path().read_bytes())
            self.assertEqual(verification.mail_path().stat().st_mode & 0o077,0)
            connection.login.side_effect=smtplib.SMTPAuthenticationError(535,b"denied")
            self.assertEqual((await submit({"password":"wrong"})).status,409)
            self.assertTrue(verification.mail_ready)
            connection.send_message.assert_not_called()
            connection.login.side_effect=None
            r=await server.post("/api/email/send",headers=h,json={"contact":"buyer@example.org"})
            self.assertEqual(r.status,200,await r.text())
            connection.login.assert_called_with("test@example.org","new-mail-value")
            connection.send_message.assert_called_once()

    async def test_rejected_smtp_login_allows_immediate_retry_after_fix(self):
        import smtplib
        from unittest.mock import patch
        server,h=await self.open_shop()
        email="customer@example.org"
        with patch("verification.send",side_effect=smtplib.SMTPAuthenticationError(535,b"denied")) as send:
            r=await server.post("/api/email/send",headers=h,json={"contact":email})
            self.assertEqual(r.status,503)
            r=await server.post("/api/email/check",headers=h,json={"contact":email,"code":send.call_args.args[1]})
            self.assertEqual(r.status,400)
        await self.verify(server,h,email)
        r=await server.post("/api/email/send",headers=h,json={"contact":email})
        self.assertEqual(r.status,429)

    async def test_logout_and_sign_in_again(self):
        server, h = await self.open_shop()
        email = "profile@example.ru"
        await self.verify(server, h, email)
        order = self.params() | {"contact": email}
        self.assertEqual((await server.post("/api/orders", headers=h, json=order)).status, 201)
        self.assertEqual((await server.get("/api/logout", headers=h)).status, 404)
        wrong = h | {"Origin": "https://other.ru"}
        self.assertEqual((await server.post("/api/logout", headers=wrong, json={})).status, 403)
        response = await server.post("/api/logout", headers=h, json={})
        self.assertEqual(response.status, 200)
        for name in (website.COOKIE, "__Host-buyer"):
            cookie = response.cookies[name]
            self.assertEqual(str(cookie["max-age"]), "0")
            self.assertTrue(cookie["secure"] and cookie["httponly"])
        self.assertEqual((await server.get("/api/profile", headers=h)).status, 401)
        page = await server.get("/", headers=h)
        guest = h | {"Cookie":page.cookies[website.COOKIE].OutputString(attrs=[])}
        self.assertEqual((await (await server.get("/api/profile", headers=guest)).json())["count"], 0)
        await self.verify(server, guest, email)
        profile = await server.get("/api/profile", headers=guest)
        self.assertEqual((await profile.json())["count"], 2)

    async def test_telegram_offer_one_email_one_use_and_cancellation(self):
        from contextlib import closing
        import promotions
        server,h=await self.open_shop()
        with closing(database.get_connection()) as db,db:
            promotions.create(db,dict(code="OLDTG",user_id=43,percent=30))
        async def profile(uid):
            return (await (await self.client.get("/api/profile",headers=self.headers(uid))).json())["codes"]
        token=(await profile(43))[0]["site_pass"]
        self.assertEqual(await profile(44),[])
        async def add(headers,t=token):
            return await server.post("/api/promo-codes/add",headers=headers,json={"token":t})
        self.assertEqual((await add(h)).status,403)
        email="customer@example.org"
        await self.verify(server,h,email)
        params=self.params()|dict(contact=email,promo_code="OLDTG")
        self.assertEqual((await server.post("/api/quote",headers=h,json=params)).status,400)
        self.assertEqual((await add(h,token[:-1]+("1" if token[-1]!="1" else "0"))).status,400)
        r=await add(h)
        self.assertEqual(r.status,200,await r.text())
        self.assertNotIn(token,await r.text())
        self.assertNotIn("site_pass",(await profile(43))[0])
        self.assertTrue((await r.json())["codes"][0]["personal"])
        other={"Origin":h["Origin"],"Cookie":(await server.get("/")).cookies[website.COOKIE].OutputString(attrs=[])}
        await self.verify(server,other,"customer+other@example.org")
        self.assertEqual((await add(other)).status,400)
        self.assertEqual((await server.post("/api/quote",headers=other,json=params)).status,400)
        with closing(database.get_connection()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM buyer_links").fetchone()[0],0)
        r=await server.post("/api/orders",headers=h,json=params)
        self.assertEqual(r.status,201,await r.text())
        order=await r.json()
        with closing(database.get_connection()) as db:
            self.assertEqual(db.execute("SELECT json_extract(details,'$.promo_code') FROM shop_orders WHERE id=?",(order["id"],)).fetchone()[0],"OLDTG")
        self.assertEqual(await profile(43),[])
        tg=self.params()|dict(promo_code="OLDTG")
        self.assertEqual((await self.client.post("/api/quote",headers=self.headers(43),json=tg)).status,400)
        self.assertEqual((await server.post(f"/api/orders/{order['id']}/withdraw",headers=h,json={})).status,200)
        self.assertEqual((await self.client.post("/api/orders",headers=self.headers(43),json=tg)).status,201)
        self.assertEqual((await server.post("/api/quote",headers=h,json=params)).status,400)

    async def test_link_from_checkout_and_share_eligible_codes_only(self):
        from contextlib import closing
        import account_links, promotions, verification, promo_recipients
        email="customer@example.org"
        secret=b"x"*32
        server,h=await self.open_shop(secret)
        path="/api/telegram-link"
        async def change(action,headers):
            return await server.post(path,headers=headers,json={"action":action})
        async def wallet(headers):
            r=await server.get("/api/promo-codes",headers=headers)
            self.assertEqual(r.status,200,await r.text())
            return {c["code"]:c["personal"] for c in (await r.json())["codes"]}
        async def profile():
            return await (await self.client.get("/api/profile",headers=self.headers(43))).json()
        self.assertEqual((await change("begin",h)).status,403)
        await self.verify(server,h,email)
        uid=verification.email_user_id(verification.digest(secret,"email:"+email))
        with closing(database.get_connection()) as db,db:
            promotions.create(db,dict(code="TELEGRAM",user_id=43,percent=30))
            promotions.create(db,dict(code="EMAIL",percent=15),recipient=promo_recipients.Recipient(uid,"abc","abc"))
            promotions.create(db,dict(code="PUBLIC",percent=50))
            promotions.create(db,dict(code="UNRELATED",user_id=44,percent=70))
        self.assertEqual(await wallet(h),{"EMAIL":True,"PUBLIC":False})
        self.assertFalse((await profile())["linked"])
        self.assertEqual((await change("begin",dict(h,Origin="https://invalid.example"))).status,403)
        begin=await (await change("begin",h)).json()
        token=begin["token"]
        self.assertEqual(begin["number"],account_links.number(token))
        signed=h|{"X-Kroog-Link":token}
        other={"Origin":h["Origin"],"Cookie":(await server.get("/")).cookies[website.COOKIE].OutputString(attrs=[])}
        await self.verify(server,other,"customer+other@example.org")
        self.assertEqual((await change("confirm",signed)).status,409)
        for _ in range(32):
            self.assertEqual(await (await server.get(path,headers=signed)).json(),{"approved":False})
        with closing(database.get_connection()) as db,db:
            self.assertTrue(account_links.waiting(db,token))
            self.assertTrue(account_links.approve(db,token,43,"buyer"))
            self.assertFalse(account_links.approve(db,token,44,"intruder"))
        self.assertEqual((await server.get(path,headers=other|{"X-Kroog-Link":token})).status,410)
        self.assertEqual(await (await server.get(path,headers=signed)).json(),{"approved":True,"label":"@buyer"})
        self.assertNotIn("TELEGRAM",await wallet(h))
        r=await change("confirm",signed)
        self.assertEqual(r.status,200,await r.text())
        self.assertTrue((await r.json())["linked"])
        self.assertEqual((await change("confirm",signed)).status,410)
        self.assertEqual(await wallet(h),{"TELEGRAM":True,"EMAIL":True,"PUBLIC":False})
        self.assertEqual(await wallet(other),{"PUBLIC":False})
        with closing(database.get_connection()) as db,db:
            promotions.create(db,dict(code="LATER",user_id=43,percent=10))
        self.assertIn("LATER",await wallet(h))
        page=await profile()
        self.assertTrue(page["linked"])
        self.assertEqual({c["code"] for c in page["codes"]},set(await wallet(h)))
        self.assertNotIn("site_pass",str(page))
        r=await server.post("/api/orders",headers=h,json=self.params()|dict(contact=email,promo_code="TELEGRAM"))
        self.assertEqual(r.status,201,await r.text())
        page=await profile()
        self.assertEqual(page["orders"],[])
        self.assertNotIn("TELEGRAM",{c["code"] for c in page["codes"]})
        for promo,status in (("TELEGRAM",400),("EMAIL",200)):
            r=await self.client.post("/api/quote",headers=self.headers(43),json=self.params()|dict(promo_code=promo))
            self.assertEqual(r.status,status,await r.text())
        pair=await self.client.post("/api/pair",headers=self.headers(43),json={})
        self.assertEqual((await server.post("/api/pair",headers=other,json=await pair.json())).status,409)

    async def test_cancel_expire_and_logout_invalidate_link(self):
        import account_links
        from contextlib import closing
        server,h=await self.open_shop()
        await self.verify(server,h,"buyer@example.org")
        path="/api/telegram-link"
        for action in ("cancel","expire","logout"):
            token=(await (await server.post(path,headers=h,json={"action":"begin"})).json())["token"]
            signed=h|{"X-Kroog-Link":token}
            if action=="expire":
                with closing(database.get_connection()) as db,db:
                    db.execute("UPDATE telegram_link_requests SET expires=0")
            elif action=="logout":
                self.assertEqual((await server.post("/api/logout",headers=h,json={})).status,200)
            else:
                self.assertEqual((await server.post(path,headers=signed,json={"action":"cancel"})).status,200)
            with closing(database.get_connection()) as db,db:
                self.assertFalse(account_links.approve(db,token,43,"buyer"))
            self.assertIn((await server.get(path,headers=signed)).status,(410,401))

    async def test_linked_limit(self):
        database.set_stock(1,20)
        server,h=await self.open_shop()
        await self.verify(server,h,"test@example.ru")
        first=await self.client.post("/api/orders",json=self.params()|{"quantity":9},headers=self.headers(43))
        self.assertEqual(first.status,201)
        pair=await self.client.post("/api/pair",headers=self.headers(43),json={})
        r=await server.post("/api/pair",headers=h,json=await pair.json())
        self.assertEqual(r.status,200,await r.text())
        r=await server.post("/api/orders",headers=h,json=self.params()|{"contact":"test@example.ru"})
        data=await r.json()
        self.assertFalse(data["reserved"])
        self.assertEqual(database.get_color(1)["stock"],11)
        r=await server.post(f'/api/orders/{data["id"]}/withdraw',headers=h,json={})
        self.assertEqual(r.status,200)
        self.assertEqual(database.get_color(1)["stock"],11)

    async def test_checkout(self):
        server, headers = await self.open_shop()
        order = self.params() | {"contact":"vinyl+test@example.ru"}
        self.assertEqual((await server.post("/api/quote",json=order,headers=headers)).status,200)
        await self.verify(server,headers,order["contact"])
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
        await self.verify(server,h,order["contact"])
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
        self.assertEqual((await server.post("/api/orders",headers=h,json=self.params())).status,403)
        self.assertEqual((await server.post("/api/orders",headers=h|{"Origin":"https://other.ru"},json={})).status,403)
        self.assertEqual((await self.client.post("/api/orders",headers=self.headers(43),
                         json=self.params()|{"contact":"me@example.ru"})).status,400)
        self.assertEqual(database.get_color(1)["stock"],5)

    async def test_new_cookie_cannot_reset_email_limit(self):
        database.set_stock(1,30)
        server,h=await self.open_shop()
        for address,expected in [("test@example.ru",True),("test+another@example.ru",False)]:
            page=await server.get("/")
            h["Cookie"]=page.cookies[website.COOKIE].OutputString(attrs=[])
            await self.verify(server,h,address)
            r=await server.post("/api/orders",headers=h,json=self.params()|{"contact":address,"quantity":8})
            self.assertEqual((await r.json())["reserved"],expected)
        self.assertEqual(database.get_color(1)["stock"],22)

    async def test_correct_email_immediately_even_when_captcha_is_required(self):
        from unittest.mock import patch
        server,h=await self.open_shop()
        with patch("verification.send") as send, patch("verification.secrets.choice",return_value="5"):
            wrong={"contact":"tyop@example.ru"}
            right={"contact":"typo@example.ru"}
            url="/api/email/send"
            self.assertEqual((await server.post(url,headers=h,json=wrong)).status,200)
            for _ in range(2):
                limited=await server.post(url,headers=h,json=wrong)
                self.assertEqual(limited.status,429)
                self.assertLessEqual(int(limited.headers["Retry-After"]),60)
            puzzle=await server.post(url,headers=h,json=right)
            self.assertIn("challenge",await puzzle.json())
            self.assertEqual(send.call_count,1)
            r=await server.post(url,headers=h,json=right | {"answer":"55555"})
            self.assertEqual(r.status,200,await r.text())
            self.assertEqual(send.call_count,2)
            self.assertEqual(send.call_args.args[0],right["contact"])
            code=send.call_args.args[1]
            verified=await server.post("/api/email/check",headers=h,json=right | {"code":code})
            self.assertEqual(verified.status,200)

    async def test_verified_browser_upload_and_checkout(self):
        server,h=await self.open_shop()
        token=secrets.token_hex(16)
        headers={"X-Upload-Id":token,"X-Upload-Field":"label_a","X-Upload-Offset":"0","X-Upload-Start":"1"}
        part=b"\xff\xd8\xffimage"
        url="/api/order-upload"
        self.assertEqual((await server.post(url,headers=h|headers,data=part)).status,403)
        await self.verify(server,h,"buyer@example.ru")
        self.assertEqual((await server.post(url,headers=h|headers|{"Origin":"https://other.ru"},data=part)).status,403)
        self.assertEqual((await server.post(url,headers=h|headers,data=part)).status,200)
        upload={"id":token,"files":{"label_a":{"name":"a.jpg","size":len(part)}}}
        data=self.params()|{"contact":"buyer@example.ru","upload":upload}
        r=await server.post("/api/orders",headers=h,json=data)
        self.assertEqual(r.status,201,await r.text())

    async def test_repeated_code_requests_require_local_challenge(self):
        from unittest.mock import patch
        server,h=await self.open_shop()
        with patch("verification.send") as send:
            for i in range(4):
                page=await server.get("/")
                h["Cookie"]=page.cookies[website.COOKIE].OutputString(attrs=[])
                r=await server.post("/api/email/send",headers=h,json={"contact":f"test{i}@example.ru"})
                self.assertEqual(r.status,200,await r.text())
            self.assertIn("challenge",await r.json())
            self.assertEqual(send.call_count,3)

    async def test_send_admission_is_bounded_before_database(self):
        import verification
        from unittest.mock import patch
        server,h=await self.open_shop()
        with patch.object(verification.SendGate,"admit",return_value=False), \
             patch("database.get_connection",side_effect=AssertionError("unexpected database access")), \
             patch("verification.send") as send:
            r=await server.post("/api/email/send",headers=h,json={"contact":"test@example.ru"})
            self.assertEqual(r.status,429)
            self.assertIn("Retry-After",r.headers)
            send.assert_not_called()

    async def test_distributed_send_challenge_and_budget_survive_restart(self):
        from unittest.mock import patch
        from contextlib import closing
        server,h=await self.open_shop()
        async def new_session():
            cookie=(await server.get("/")).cookies[website.COOKIE]
            return h | {"Cookie":cookie.OutputString(attrs=[])}
        with patch("verification.send") as send, \
             patch("verification.client_key",side_effect=iter(range(-50,-100,-1))), \
             patch("verification.secrets.choice",return_value="5"):
            for n in range(3):
                r=await server.post("/api/email/send", headers=await new_session(),
                                    json={"contact":f"person{n}@example.ru"})
                self.assertEqual((await r.json()).get("ok"),True)
            # New address, session and network. A global burst requires a challenge.
            headers=await new_session()
            address={"contact":"fourth@example.ru"}
            r=await server.post("/api/email/send",headers=headers,json=address)
            self.assertIn("challenge",await r.json())
            self.assertEqual(send.call_count,3)
            r=await server.post("/api/email/send",headers=headers,json=address | {"answer":"55555"})
            self.assertTrue((await r.json())["ok"])
            self.assertEqual(send.call_count,4)
            code=send.call_args.args[1]
            # Preload the global window without issuing more codes.
            with closing(database.get_connection()) as db,db:
                db.execute("INSERT INTO web_code_sends SELECT sent_at FROM web_code_sends")
                db.execute("INSERT INTO web_code_sends SELECT sent_at FROM web_code_sends LIMIT 4")
            shop.setup()
            other,other_headers=await self.open_shop()
            r=await other.post("/api/email/send",headers=other_headers,json={"contact":"next@example.ru"})
            self.assertEqual(r.status,429)
            self.assertGreater(int(r.headers["Retry-After"]),0)
            self.assertEqual(send.call_count,4)
            r=await server.post("/api/email/check",headers=headers,json=address | {"code":code})
            self.assertEqual(r.status,200,await r.text())

    async def test_send_window_boundaries_and_last_slot(self):
        import asyncio, verification
        from aiohttp import web
        from contextlib import closing
        now=200000.25
        for maximum,seconds in verification.SEND_LIMITS:
            with closing(database.get_connection()) as db,db:
                db.execute("DELETE FROM web_code_sends")
                # Spread events evenly so that shorter windows have room.
                db.executemany("INSERT INTO web_code_sends VALUES(?)",
                               [(now-seconds+i*seconds/maximum,) for i in range(maximum)])
                with self.assertRaises(web.HTTPTooManyRequests):
                    verification.check_send_budget(db,now-0.01)
                verification.check_send_budget(db,now)
                self.assertLessEqual(db.execute("SELECT COUNT(*) FROM web_code_sends").fetchone()[0],maximum)
        with closing(database.get_connection()) as db,db:
            db.execute("DELETE FROM web_code_sends")
            db.executemany("INSERT INTO web_code_sends VALUES(?)",[(now,)]*11)
        def reserve():
            with closing(database.get_connection()) as db,db:
                db.execute("BEGIN IMMEDIATE")
                try:
                    verification.check_send_budget(db,now)
                except web.HTTPTooManyRequests:
                    return False
                db.execute("INSERT INTO web_code_sends VALUES(?)",(now,))
                return True
        results=await asyncio.gather(*(asyncio.to_thread(reserve) for _ in range(6)))
        self.assertEqual(sum(results),1)

    async def test_code_admission_half_second_burst(self):
        import verification
        from unittest.mock import patch
        # A fake clock and the in-memory bucket only. No HTTP, DB or SMTP.
        from types import SimpleNamespace
        instant=0.0
        with patch.object(verification, "time", SimpleNamespace(monotonic=lambda:instant)):
            gate=verification.SendGate()
            allowed=0
            for batch in range(500):
                instant=batch/1000
                allowed+=sum(gate.admit() for _ in range(200))
            self.assertEqual(allowed,13)
            instant=20.0
            self.assertEqual(sum(gate.admit() for _ in range(15)),12)


class OwnerWebsiteTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=BrowserTests.asyncSetUp
    asyncTearDown=BrowserTests.asyncTearDown
    open_shop=BrowserTests.open_shop
    verify=BrowserTests.verify
    headers=BrowserTests.headers
    params=BrowserTests.params

    async def test_mail_setup_requires_paired_owner_and_same_origin(self):
        from unittest.mock import patch
        server,h=await self.open_shop()
        owner="shop.owner@example.org"
        await self.verify(server,h,owner)
        path="/api/mail/setup"
        with patch.object(website,"OWNER_EMAIL",owner),patch("verification.smtp_transaction") as smtp:
            self.assertEqual((await server.post(path,headers=h,json={})).status,404)
            code=await (await self.client.post("/api/pair",json={},headers=self.headers(42))).json()
            self.assertEqual((await server.post("/api/pair",json=code,headers=h)).status,200)
            self.assertEqual((await server.post(path,headers=h|{"Origin":"https://other.invalid"},json={})).status,403)
            smtp.assert_not_called()
            self.assertEqual((await server.post(path,headers=h,json={})).status,200)
            smtp.assert_called_once_with(password=None)
            r=await server.post(path,headers=h,json={"password":"fixture"})
            self.assertEqual(await r.json(),{"ok":True})
            smtp.assert_called_with(password="fixture")
            await server.post("/api/logout",headers=h,json={})
            self.assertEqual((await server.post(path,headers=h,json={})).status,404)
            self.assertEqual(smtp.call_count,2)

    async def test_issue_by_exact_email_and_order_phone(self):
        from unittest.mock import patch
        server,h=await self.open_shop(b"k"*32)
        owner="shop.owner@gmail.com"
        email="customer+blue@example.org"
        path="/api/promos/recipient"
        self.assertEqual((await server.post(path,headers=h,json={"recipient":email})).status,404)
        await self.verify(server,h,owner)
        code=await (await self.client.post('/api/pair',json={},headers=self.headers(42))).json()
        await server.post('/api/pair',json=code,headers=h)
        with patch.object(website,"OWNER_EMAIL",owner):
            hit=await server.post(path,headers=h,json={"recipient":email.upper()})
            self.assertEqual(hit.status,200,await hit.text())
            key=(await hit.json())["key"]
            self.assertIsInstance(key,str)
            self.assertLess(int(key),-(1<<61))
            r=await server.post('/api/promos',headers=h,json=dict(code="PERSONAL",percent=17,
                              recipient=email,recipient_key=key))
            self.assertEqual(r.status,200,await r.text())
            promo=(await r.json())["promos"][0]
            self.assertEqual(promo["user_id"],key)
            self.assertNotIn(email,promo["recipient_label"])
            self.assertIsNotNone(promo["expires_at"])
        # A stock-limit alias, a guest, and a different Telegram account cannot use the code.
        await server.post("/api/logout",headers=h,json={})
        async def open_again():
            cookie=(await server.get("/")).cookies[website.COOKIE]
            return {"Origin":h["Origin"],"Cookie":cookie.OutputString(attrs=[])}
        buyer=await open_again()
        async def wallet(headers):
            return (await (await server.get("/api/promo-codes",headers=headers)).json())["codes"]
        self.assertEqual(await wallet(buyer),[])
        await self.verify(server,buyer,"customer@example.org")
        self.assertEqual(await wallet(buyer),[])
        self.assertEqual((await server.post("/api/quote",headers=buyer,json=self.params()|dict(promo_code="PERSONAL"))).status,400)
        buyer=await open_again()
        await self.verify(server,buyer,email)
        self.assertEqual([x["code"] for x in await wallet(buyer)],["PERSONAL"])
        r=await server.post("/api/orders",headers=buyer,json=self.params()|dict(contact=email,
                          promo_code="PERSONAL",extra_contact="+7 999 111-22-33"))
        self.assertEqual(r.status,201,await r.text())
        self.assertEqual(await wallet(buyer),[])
        with patch.dict("os.environ",KROOG_WEB_SECRET="k"*32):
            r=await self.client.post(path,headers=self.headers(42),json={"recipient":"89991112233"})
            self.assertEqual(r.status,200,await r.text())
            self.assertEqual((await r.json())["key"],key)
        with patch.dict("os.environ",KROOG_WEB_SECRET="x"*32):
            # A different signing key must not resolve the saved order by phone.
            r=await self.client.post(path,headers=self.headers(42),json={"recipient":"89991112233"})
            self.assertEqual(r.status,400)

    async def test_paired_owner(self):
        from unittest.mock import patch
        server,h=await self.open_shop()
        email='shop.owner@gmail.com'
        await self.verify(server,h,email)
        async def catalog():
            return await (await server.get("/api/catalog",headers=h)).json()
        with patch.object(website,"OWNER_EMAIL",email):
            self.assertFalse((await catalog())['admin'])
            self.assertEqual((await server.post("/api/delivery-balances",headers=h,json={"op":"status"})).status,404)
            code=await (await self.client.post('/api/pair',json={},headers=self.headers(42))).json()
            r=await server.post('/api/pair',json=code,headers=h)
            self.assertEqual(r.status,200)
            self.assertTrue((await catalog())['admin'])
            self.assertEqual((await server.post("/api/delivery-balances",headers=h,json={"op":"status"})).status,200)
            for path in ('orders','promos','inquiries','privacy/journal','reviews?pending=1'):
                self.assertEqual((await server.get('/api/'+path,headers=h)).status,200,path)
            self.assertEqual((await server.get('/api/release',headers=h)).status,404)
            payload=dict(color=1,stock=4,previous=5)
            self.assertEqual((await server.post('/api/stock',headers=h|dict(Origin='https://invalid.example'),json=payload)).status,403)
            self.assertEqual((await server.post('/api/stock',headers=h,json=payload)).status,200)
            self.assertEqual(database.get_color(1)['stock'],4)
            self.assertEqual((await server.post('/api/orders',headers=h,json=self.params()|dict(contact=email))).status,201)
            with patch.dict('os.environ',KROOG_RK_MODE='test',KROOG_RK_TEST_1='test1',KROOG_RK_TEST_2='test2'):
                self.assertEqual((await server.post('/api/robokassa/test',headers=h,json={})).status,200)
            with patch.object(website,'OWNER_EMAIL','shopowner@gmail.com'):
                self.assertFalse((await catalog())['admin'])
                self.assertEqual((await server.get('/api/orders',headers=h|self.headers(42))).status,404)
            await server.post('/api/logout',headers=h,json={})
            self.assertEqual((await server.get('/api/orders',headers=h)).status,404)
