"""End-to-end Mini App order tests without Telegram or a production database."""
import hashlib
import hmac
import json
import os
from unittest.mock import patch
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from urllib.parse import urlencode

from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer

import config
import database
import shop


class MiniAppOrderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_path = database.DB_PATH
        self.old_token = config.BOT_TOKEN
        self.old_admin = config.ADMIN_ID
        database.DB_PATH = str(Path(self.tmp.name) / "data" / "kroog.db")
        config.BOT_TOKEN = "012345:TEST_ONLY"
        config.ADMIN_ID = 42
        database.init_db()
        shop.setup()
        database.set_stock(1, 5)
        self.client = TestClient(TestServer(shop.application()))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        database.DB_PATH = self.old_path
        config.BOT_TOKEN = self.old_token
        config.ADMIN_ID = self.old_admin
        self.tmp.cleanup()

    def headers(self, user_id):
        values = {
            "auth_date": str(int(time.time())),
            "user": json.dumps({"id": user_id, "first_name": "Тест"}, ensure_ascii=False,
                               separators=(",", ":")),
        }
        signed = "\n".join(f"{key}={values[key]}" for key in sorted(values))
        secret = hmac.digest(b"WebAppData", config.BOT_TOKEN.encode(), "sha256")
        values["hash"] = hmac.new(secret, signed.encode(), "sha256").hexdigest()
        return {"X-Telegram-Init-Data": urlencode(values)}

    def params(self):
        return {
            "color": 1, "quantity": 2, "sleeve": True,
            "label": True, "rush": False, "contact": "@client",
            "consent_version": shop.CONSENT_VERSION, "request_id": str(uuid.uuid4()),
        }

    async def submit(self, params, files=True):
        form = FormData()
        form.add_field("payload", json.dumps(params, ensure_ascii=False))
        if files:
            for key in ("sleeve_front", "sleeve_back", "label_a", "label_b"):
                form.add_field(key, b"\xff\xd8\xff" + b"TEST FILE " + key.encode(),
                               filename=key + ".jpg", content_type="image/jpeg")
        return await self.client.post("/api/orders", data=form, headers=self.headers(43))

    async def test_compact_order_history_and_cancel_only_tests_once(self):
        database.set_stock(1, 20)
        for _ in range(8):
            response = await self.client.post("/api/orders",json=self.params()|{"quantity":1},headers=self.headers(43))
            self.assertEqual(response.status,201,await response.text())
        first = await self.client.get("/api/orders",headers=self.headers(42))
        page = await first.json()
        self.assertEqual([o["id"] for o in page["orders"]],[8,7,6,5,4])
        self.assertEqual(page["next_before"],4)
        second = await self.client.get("/api/orders?before=4",headers=self.headers(42))
        self.assertEqual([o["id"] for o in (await second.json())["orders"]],[3,2,1])
        payload={"confirm":"cancel-test-orders-1-7"}
        self.assertEqual((await self.client.post("/api/orders/cancel-tests",json=payload,headers=self.headers(43))).status,403)
        await self.client.post("/api/orders/1/cancel",json={},headers=self.headers(42))
        for expected in (6,0):
            response=await self.client.post("/api/orders/cancel-tests",json=payload,headers=self.headers(42))
            self.assertEqual(response.status,200,await response.text())
            self.assertEqual((await response.json())["cancelled"],expected)
            self.assertEqual(database.get_color(1)["stock"],20)  # Eighth order had no reservation.
        with database.get_connection() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT cancelled FROM shop_orders ORDER BY id")],[1]*7+[0])

    async def test_public_privacy_policy(self):
        response = await self.client.get("/privacy")
        self.assertEqual(response.status,200)
        self.assertIn("Политика обработки персональных данных",await response.text())

    async def test_manager_journal_is_private_and_independent_of_notifications(self):
        first = await self.client.post("/api/orders", json=self.params(), headers=self.headers(43))
        second = await self.client.post("/api/orders", json=self.params(), headers=self.headers(43))
        self.assertEqual(first.status, 201, await first.text())
        self.assertEqual(second.status, 201, await second.text())
        ids = [(await first.json())["id"], (await second.json())["id"]]
        for headers, status in (({}, 401), (self.headers(43), 403)):
            result = await self.client.get("/api/orders", headers=headers)
            self.assertEqual(result.status, status)
        result = await self.client.get("/api/orders", headers=self.headers(42))
        self.assertEqual(result.status, 200)
        entries = (await result.json())["orders"]
        self.assertEqual([e["id"] for e in entries], ids[::-1])
        self.assertTrue(all(not e["notified"] for e in entries))
        self.assertNotIn("contact", entries[0])
        self.assertEqual(database.get_color(1)["stock"], 1)
        self.assertEqual((await self.client.get(f"/api/orders/{ids[0]}", headers=self.headers(42))).status, 200)

    async def test_notification_failure_does_not_block_other_orders_and_retries(self):
        from unittest.mock import AsyncMock
        from aiogram.exceptions import TelegramBadRequest
        from aiogram.methods import SendMessage
        first = await self.client.post("/api/orders", json=self.params(), headers=self.headers(43))
        second = await self.client.post("/api/orders", json=self.params(), headers=self.headers(43))
        self.assertEqual(first.status, 201)
        self.assertEqual(second.status, 201)
        bot = AsyncMock()
        bot.send_message.side_effect = [RuntimeError("offline"), None]
        with patch.object(config, "MINIAPP_URL", "https://example.com/?version=1"):
            await shop.notify_once(bot)
            with database.get_connection() as db:
                self.assertEqual([r[0] for r in db.execute("SELECT notified FROM shop_orders ORDER BY id")], [0, 1])
            bot.send_message.reset_mock()
            bot.send_message.side_effect = [TelegramBadRequest(method=SendMessage(chat_id=42, text="test"), message="bad button"), None]
            await shop.notify_once(bot)
            self.assertEqual(bot.send_message.await_count, 2)
            self.assertNotIn("reply_markup", bot.send_message.await_args.kwargs)
            self.assertNotIn("@client", str(bot.send_message.call_args_list))
            self.assertNotIn("Тест", str(bot.send_message.call_args_list))
            with database.get_connection() as db:
                self.assertEqual([r[0] for r in db.execute("SELECT notified FROM shop_orders ORDER BY id")], [1, 1])
            self.assertEqual(database.get_color(1)["stock"], 1)

    async def test_new_order_keeps_only_username_and_technical_id(self):
        for invalid in ("+79991234567", "89991234567", "Иван Иванов", "me@example.com"):
            response = await self.client.post("/api/orders", json=self.params()|{"contact":invalid}, headers=self.headers(43))
            self.assertEqual(response.status, 400)
        response = await self.client.post("/api/orders", json=self.params()|{"contact":"client"}, headers=self.headers(43))
        self.assertEqual(response.status, 201)
        oid=(await response.json())["id"]
        result=await self.client.get(f"/api/orders/{oid}",headers=self.headers(42))
        data=await result.json()
        self.assertEqual(data["contact"],"@client")
        self.assertEqual(data["user_id"],43)
        self.assertNotIn("name",data)

    async def test_live_version_endpoint_and_uncached_index(self):
        response = await self.client.get("/")
        self.assertEqual(response.status, 200)
        self.assertIn("no-store", response.headers.get("Cache-Control", ""))
        html = await response.text()
        self.assertIn('name="kroog-release" content="'+shop.RELEASE+'"', html)
        release = await self.client.get("/api/release")
        self.assertEqual(release.status, 200)
        self.assertEqual((await release.json())["release"], shop.RELEASE)
        self.assertIn("no-store", release.headers.get("Cache-Control", ""))

    async def test_deployment_status_is_public_but_secrets_are_not(self):
        path = Path(self.tmp.name) / "deploy-status.json"
        path.write_text(json.dumps({"enabled": True, "phase": "running",
                                    "current_sha": "a" * 40,
                                    "private_path": "/private/volume", "token": "TEST_SECRET"}))
        with patch.dict(os.environ, {"KROOG_DEPLOY_STATUS": str(path)}):
            response = await self.client.get("/api/release")
            data = await response.json()
        self.assertEqual(data["commit"], "a" * 40)
        self.assertTrue(data["autodeploy"]["enabled"])
        self.assertNotIn("token", data["autodeploy"])
        self.assertNotIn("private_path", data["autodeploy"])

    async def test_first_paint_before_external_resources(self):
        html=await (await self.client.get("/")).text()
        ready=html.index("<script>kroogReady()")
        self.assertLess(html.index('id="boot"'),ready)
        self.assertLess(ready,html.index("https://telegram.org/"))
        self.assertLess(ready,html.index('rel="stylesheet"'))
        self.assertEqual(html.count('rel="stylesheet" media="print"'),2)

    async def test_lossless_startup(self):
        import gzip
        for path in ["/","/assets/shop.js","/assets/shop.css","/assets/brand.css","/assets/ambient.js","/assets/typography.js"]:
            raw=await self.client.get(path,headers={"Accept-Encoding":"identity"})
            original=await raw.read()
            compressed=await self.client.get(path,headers={"Accept-Encoding":"gzip"},auto_decompress=False)
            self.assertEqual(compressed.headers.get("Content-Encoding"),"gzip")
            data=await compressed.read()
            self.assertEqual(gzip.decompress(data),original)
            self.assertLess(len(data),len(original))
        font=await self.client.get("/assets/onest.woff2",headers={"Accept-Encoding":"gzip"})
        self.assertEqual(await font.read(),(shop.APP/"assets"/"onest.woff2").read_bytes())

    async def test_deployed_commit_invalidates_all_script_and_css_urls(self):
        with patch.dict(os.environ, {"KROOG_COMMIT": "b" * 40}):
            response = await self.client.get("/")
            html = await response.text()
        for asset in ("brand.css", "shop.css", "ambient.js", "shop.js"):
            self.assertIn("/assets/" + asset + "?v=" + "b" * 40, html)

    async def test_print_proof_and_customer_artwork_roundtrip(self):
        path = "/api/orders/0"
        self.assertEqual((await self.client.get(path, headers=self.headers(43))).status, 403)
        proof = await (await self.client.get(path, headers=self.headers(42))).json()
        self.assertTrue(proof["proof"])
        self.assertEqual(set(proof["files"]), shop.artwork.FIELDS)
        form = FormData()
        form.add_field("payload", json.dumps(self.params()))
        originals = {}
        for key in proof["files"]:
            url = path + "/artwork/" + key
            self.assertEqual((await self.client.get(url, headers=self.headers(43))).status, 403)
            source = await self.client.get(url, headers=self.headers(42))
            self.assertIn("no-store", source.headers["Cache-Control"])
            originals[key] = await source.read()
            self.assertTrue(originals[key].startswith(b"\xff\xd8\xff"))
            form.add_field(key, originals[key], filename=key+".jpg", content_type="image/jpeg")
        self.assertEqual((await self.client.get(path+"/artwork/other", headers=self.headers(42))).status, 404)
        self.assertEqual(database.get_color(1)["stock"], 5)
        with database.get_connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM shop_orders").fetchone()[0], 0)
        created = await self.client.post("/api/orders", data=form, headers=self.headers(43))
        self.assertEqual(created.status, 201, await created.text())
        url = "/api/orders/" + str((await created.json())["id"])
        detail = await (await self.client.get(url, headers=self.headers(42))).json()
        self.assertEqual(set(detail["files"]), set(originals))
        for key, data in originals.items():
            saved = await self.client.get(url+"/artwork/"+key, headers=self.headers(42))
            self.assertEqual(await saved.read(), data)

    async def send_track(self, key, filename, content):
        import io
        form = FormData()
        form.add_field("payload", json.dumps(dict(self.params(), duration_b="0:02", rpm=45)))
        form.add_field(key, io.BytesIO(content), filename=filename)
        return await self.client.post("/api/orders", data=form, headers=self.headers(43))

    @staticmethod
    def recording(seconds):
        import io
        import wave
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as w:
            w.setparams((1, 1, 8000, 0, "NONE", ""))
            w.writeframes(bytes(seconds * 8000))
        return buffer.getvalue()

    async def test_audio_rejects_video_and_overlong_uploads(self):
        wav = self.recording(2)
        for name, content in [("bad.mp4", wav), ("renamed.mp3", b"....ftypisom"),
                              ("video.ogg", b"OggS" + bytes(23) + b"theora"),
                              ("audio.m4a", b"....ftypM4A "), ("long.wav", self.recording(661))]:
            self.assertEqual((await self.send_track("audio_b_01", name, content)).status, 400, name)

    async def test_audio_attached_by_side_private_and_bounded(self):
        wav = self.recording(2)
        for key, name, data in [("audio_a_31", "test.wav", wav), ("label_a", "test.wav", wav),
                                ("audio_a_01", "test.jpg", wav), ("audio_b_01", "test.wav", b"bad")]:
            self.assertEqual((await self.send_track(key, name, data)).status, 400)
        from unittest.mock import patch
        with patch("artwork.MAX_AUDIO", 32):
            self.assertEqual((await self.send_track("audio_a_01", "test.wav", wav)).status, 413)
        result = await self.send_track("audio_b_01", "test.wav", wav)
        self.assertEqual(result.status, 201, await result.text())
        path = "/api/orders/" + str((await result.json())["id"]) + "/artwork/audio_b_01"
        self.assertEqual((await self.client.get(path, headers=self.headers(43))).status, 403)
        self.assertEqual(await (await self.client.get(path, headers=self.headers(42))).read(), wav)

    async def test_studio_module(self):
        response = await self.client.get("/assets/builder.js")
        self.assertEqual(response.status, 200)
        module = await response.text()
        self.assertIn("export function createStudio", module)
        self.assertIn("return studioAPI", module)
        self.assertNotIn("for(const i of textured)readyStock", module)

    async def test_artwork_order_is_saved_and_private(self):
        response = await self.submit(self.params())
        self.assertEqual(response.status, 201, await response.text())
        order_id = (await response.json())["id"]
        self.assertEqual(database.get_color(1)["stock"], 3)
        with database.get_connection() as db:
            details = json.loads(db.execute(
                "SELECT details FROM shop_orders WHERE id=?", (order_id,)
            ).fetchone()["details"])
        self.assertEqual(len(details["files"]), 4)
        file_url = f"/api/orders/{order_id}/artwork/sleeve_front"
        unauthorized = await self.client.get(file_url, headers=self.headers(43))
        self.assertEqual(unauthorized.status, 403)
        permitted = await self.client.get(file_url, headers=self.headers(42))
        self.assertEqual(permitted.status, 200)
        self.assertEqual(await permitted.read(), b"\xff\xd8\xffTEST FILE sleeve_front")

    async def test_staged_order_four_designs_and_audio_survive_lost_response(self):
        import artwork
        params = self.params()
        parts = {key: b"\xff\xd8\xff" + key.encode() + bytes(artwork.MAX_CHUNK) for key in artwork.FIELDS}
        parts["audio_b_01"] = self.recording(2)
        for expected in [201, 200]:
            token = uuid.uuid4().hex
            entries = {}
            for key, raw in parts.items():
                for pos in range(0, len(raw), artwork.MAX_CHUNK):
                    headers = self.headers(43) | {"X-Upload-Id": token, "X-Upload-Field": key,
                        "X-Upload-Offset": str(pos)}
                    if not pos and not entries:
                        headers["X-Upload-Start"] = "1"
                    chunk = raw[pos:pos+artwork.MAX_CHUNK]
                    for _ in range(2):
                        r = await self.client.post("/api/order-upload", headers=headers, data=chunk)
                        self.assertEqual(r.status, 200, await r.text())
                        self.assertEqual((await r.json())["offset"], pos+len(chunk))
                entries[key] = {"name": key + (".wav" if key.startswith("audio") else ".jpg"), "size": len(raw)}
            data = params | {"upload": {"id": token, "files": entries}}
            r = await self.client.post("/api/orders", headers=self.headers(43), json=data)
            self.assertEqual(r.status, expected, await r.text())
            order_id = (await r.json())["id"]
            for key, raw in parts.items():
                saved = await self.client.get(f"/api/orders/{order_id}/artwork/{key}", headers=self.headers(42))
                self.assertEqual(await saved.read(), raw)
            self.assertEqual(database.get_color(1)["stock"], 3)
            self.assertEqual(list(artwork.directory().glob(".*")), [])

    async def test_separate_upload_budgets_and_large_offsets(self):
        import artwork
        from aiohttp import web
        gib = 1024 ** 3
        token = uuid.uuid4().hex
        folder = artwork.incoming(43, token)
        folder.mkdir(parents=True)
        for key in sorted(artwork.FIELDS) + ["audio_a_01"]:
            limit = gib * 2 if key.startswith("audio") else gib
            # Sparse files exercise offsets above a billion without allocating gigabytes.
            with (folder / key).open("wb") as target:
                target.truncate(limit - 1)
            headers = {"X-Upload-Id": token, "X-Upload-Field": key, "X-Upload-Offset": str(limit - 1)}
            self.assertEqual(artwork.append_chunk(43, headers, b"z"), limit)
            with self.assertRaises(web.HTTPRequestEntityTooLarge):
                artwork.append_chunk(43, headers | {"X-Upload-Offset":str(limit)}, b"x")
        with self.assertRaises(web.HTTPRequestEntityTooLarge):
            artwork.append_chunk(43, headers | {"X-Upload-Offset":"0", "X-Upload-Field":"audio_b_01"}, b"x")

    async def test_side_zip_is_private_ordered_and_lossless(self):
        import io
        import zipfile
        form = FormData()
        form.add_field("payload", json.dumps(self.params()))
        for key, seconds in (("audio_a_02",2), ("audio_b_01",3), ("audio_a_01",1)):
            form.add_field(key, self.recording(seconds), filename="track.wav")
        r = await self.client.post("/api/orders", data=form, headers=self.headers(43))
        self.assertEqual(r.status, 201, await r.text())
        path = "/api/orders/" + str((await r.json())["id"]) + "/artwork/audio_a"
        self.assertEqual((await self.client.get(path, headers=self.headers(43))).status, 403)
        r = await self.client.get(path, headers=self.headers(42))
        self.assertEqual(r.status, 200)
        self.assertIn("no-store", r.headers["Cache-Control"])
        with zipfile.ZipFile(io.BytesIO(await r.read())) as archive:
            self.assertEqual(archive.namelist(), ["A01 track.wav","A02 track.wav"])
            for i, name in enumerate(archive.namelist(), start=1):
                self.assertEqual(archive.read(name), self.recording(i))

    async def test_extra_contact_follows_order_channel(self):
        from aiohttp import web
        email = "buyer+record@example.org"
        for is_web in (True, False):
            self.assertEqual(shop.order_notes({"comment":"  ", "extra_contact":" "}, is_web=is_web), {})
            self.assertEqual(shop.order_notes({"extra_contact":"8 (999) 123-45-67"}, is_web=is_web),
                             {"extra_contact":"+79991234567"})
            with self.assertRaises(web.HTTPBadRequest):
                shop.order_notes({"extra_contact":email if is_web else "@example"}, is_web=is_web)
        self.assertEqual(shop.order_notes({"extra_contact":"https://t.me/example"}, is_web=True),
                         {"extra_contact":"@example"})
        for invalid in ("wrong@", "onlyname", "a@b", "a@example.org\nb@b.ru", "a"*65+"@test.org"):
            with self.assertRaises(web.HTTPBadRequest):
                shop.order_notes({"extra_contact":invalid}, is_web=False)
        r = await self.client.post("/api/orders", json=self.params() | {"extra_contact":email},
                                   headers=self.headers(43))
        self.assertEqual(r.status, 201, await r.text())
        oid = (await r.json())["id"]
        details = await (await self.client.get(f"/api/orders/{oid}", headers=self.headers(42))).json()
        self.assertEqual(details["contact"], "@client")
        self.assertEqual(details["extra_contact"], email)

    async def test_order_notes_and_retention(self):
        from aiohttp import web
        for bad in [{"comment":"я"*5001}, {"extra_contact":3}, {"comment":3}, {"comment":"\x00"}]:
            with self.assertRaises(web.HTTPBadRequest):
                shop.order_notes(bad, is_web=False)
        data = self.params() | {"comment":"🎵"*5000,"extra_contact":"8 (999) 123-45-67"}
        r = await self.client.post("/api/orders", json=data, headers=self.headers(43))
        self.assertEqual(r.status, 201, await r.text())
        oid = (await r.json())["id"]
        path = f"/api/orders/{oid}"
        self.assertEqual((await self.client.get(path, headers=self.headers(43))).status, 403)
        manager = await (await self.client.get(path, headers=self.headers(42))).json()
        self.assertEqual(manager["extra_contact"], "+79991234567")
        self.assertEqual(manager["comment"], data["comment"])
        with database.get_connection() as db:
            row = db.execute("SELECT * FROM shop_orders WHERE id=?", (oid,)).fetchone()
            shop.erase_materials(db, row, int(time.time()), "retention")
            after = json.loads(db.execute("SELECT details FROM shop_orders WHERE id=?", (oid,)).fetchone()[0])
            self.assertNotIn("comment", after)
            self.assertNotIn("extra_contact", after)
            self.assertIn("contact", after)

    async def test_crop_and_original(self):
        crop = {"zoom":1.5,"dx":0.1,"dy":-0.1}
        bad = await self.submit(self.params() | {"artwork_crops":{"label_a":crop | {"zoom":99}}})
        self.assertEqual(bad.status, 400)
        r = await self.submit(self.params() | {"artwork_crops":{"label_a":crop}})
        self.assertEqual(r.status, 201, await r.text())
        url = "/api/orders/" + str((await r.json())["id"])
        manager = await (await self.client.get(url, headers=self.headers(42))).json()
        self.assertEqual(manager["files"]["label_a"]["crop"], crop)
        image = await self.client.get(url+"/artwork/label_a", headers=self.headers(42))
        self.assertEqual(await image.read(), b"\xff\xd8\xffTEST FILE label_a")

    async def test_staged_upload_boundaries_and_retention(self):
        import artwork
        excessive = self.params() | {"padding": "x"*artwork.MAX_PAYLOAD}
        for body in (excessive, excessive | {"upload": {}}):
            rejected = await self.client.post("/api/orders", headers=self.headers(43), json=body)
            self.assertEqual(rejected.status, 413)
        token = uuid.uuid4().hex
        headers = self.headers(43) | {"X-Upload-Id": token, "X-Upload-Field": "label_a",
            "X-Upload-Offset": "0", "X-Upload-Start": "1"}
        url = "/api/order-upload"
        async def send(body, **extra):
            return (await self.client.post(url, headers=headers | extra, data=body)).status
        self.assertEqual(await send(bytes(artwork.MAX_CHUNK+1)), 413)
        self.assertEqual(await send(b"bad", **{"X-Upload-Field":"other"}), 400)
        self.assertEqual(await send(b"abc"), 200)
        self.assertEqual(await send(b"xyz"), 409)
        self.assertEqual(await send(b"xyz", **{"X-Upload-Offset":"4"}), 409)
        with patch("artwork.MAX_LABEL", 4):
            self.assertEqual(await send(b"xyz", **{"X-Upload-Offset":"3"}), 413)
        with patch("artwork.MAX_LABEL", 2):
            self.assertEqual(await send(b"xyz", **{"X-Upload-Field":"label_b"}), 413)
        entries = {"label_a":{"name":"a.jpg","size":3}}
        data = self.params() | {"upload":{"id":token,"files":entries}}
        for user, status in [(44, 409), (43, 400)]:
            response = await self.client.post("/api/orders", headers=self.headers(user), json=data)
            self.assertEqual(response.status, status)
        self.assertEqual(list(artwork.directory().iterdir()), [])
        self.assertEqual(await send(b"abc"), 200)
        shop.sweep_privacy(int(time.time()) + artwork.UPLOAD_TTL + 1)
        self.assertEqual(list(artwork.directory().iterdir()), [])
        self.assertEqual(database.get_color(1)["stock"], 5)

    async def test_retry_is_idempotent(self):
        params = self.params()
        first = await self.submit(params)
        self.assertEqual(first.status, 201, await first.text())
        order_id = (await first.json())["id"]
        second = await self.submit(params)
        self.assertEqual(second.status, 200, await second.text())
        self.assertEqual((await second.json())["id"], order_id)
        self.assertEqual(database.get_color(1)["stock"], 3)

    async def test_cancel_returns_stock_once(self):
        response = await self.submit(self.params())
        order_id = (await response.json())["id"]
        for _ in range(2):
            cancelled = await self.client.post(
                f"/api/orders/{order_id}/cancel",
                json={}, headers=self.headers(42))
            self.assertEqual(cancelled.status, 200)
        self.assertEqual(database.get_color(1)["stock"], 5)

    async def test_files_require_matching_print_option(self):
        params = self.params()
        params["sleeve"] = False
        response = await self.submit(params)
        self.assertEqual(response.status, 400)
        self.assertEqual(database.get_color(1)["stock"], 5)


    async def test_supplier_colours_visible_and_stock_preserved(self):
        # Existing stock is never reset during catalogue migrations.
        database.init_db()
        self.assertEqual(database.get_color(1)["stock"], 5)
        response = await self.client.get("/api/catalog", headers=self.headers(43))
        self.assertEqual(response.status, 200)
        public = await response.json()
        self.assertFalse(public["admin"])
        by_name = {p["name"]: p for p in public["colors"]}
        self.assertGreaterEqual(len(by_name), 32)
        self.assertEqual(by_name["Оранжевый прозрачный"]["atlas"], 24)
        self.assertEqual(by_name["Прозрачный"]["price"], 4400)
        self.assertEqual(by_name["Ночной переливающийся"]["price"], 7000)
        self.assertNotIn("Русалка", by_name)
        self.assertEqual(by_name["Чёрный"]["stock"], 5)
        self.assertEqual(by_name["Оранжевый прозрачный"]["stock"], 0)

    async def test_plain_blue_retired(self):
        from unittest.mock import AsyncMock
        # New installs have no placeholder. Simulate an existing store with
        # a stale selection, a subscription and even a positive legacy stock.
        request = self.params()
        with database.get_connection() as db:
            self.assertIsNone(db.execute("SELECT id FROM colors WHERE name='Голубой'").fetchone())
            old = db.execute("INSERT INTO colors(name,stock,is_black) VALUES('Голубой',3,0)").lastrowid
            db.execute("UPDATE colors SET stock=7 WHERE name='Голубой марбл'")
            db.execute("INSERT INTO shop_inquiries(user_id,color_id,contact,request_id,arrival) "
                       "VALUES(43,?,?,?,0)", (old, request["contact"], request["request_id"]))
        database.init_db()
        database.init_db()
        shop.setup()
        self.assertIsNone(database.get_color(old))
        for rows in (database.get_all_colors(), database.get_available_colors()):
            self.assertNotIn(old, {row["id"] for row in rows})
        for uid in (42, 43):
            result = await self.client.get("/api/catalog", headers=self.headers(uid))
            colors = (await result.json())["colors"]
            by_name = {item["name"]: item for item in colors}
            self.assertNotIn("Голубой", by_name)
            self.assertEqual(len(colors), 32)
            marble = by_name["Голубой марбл"]
            self.assertEqual((marble["stock"], marble["atlas"]), (7, 4))
            self.assertEqual(by_name["Голубой пастельный"]["atlas"], 5)
        request["color"] = old
        for path, code in (("quote", 409), ("orders", 409), ("inquiries", 404)):
            res = await self.client.post("/api/"+path, json=request, headers=self.headers(43))
            self.assertEqual(res.status, code, await res.text())
        res = await self.client.post("/api/stock", json={"color":old, "stock":5, "previous":3},
                                     headers=self.headers(42))
        self.assertEqual(res.status, 409)
        res = await self.client.get("/api/inquiries", headers=self.headers(42))
        result = await res.json()
        self.assertEqual((result["inquiries"], result["count"]), ([], 0))
        bot = AsyncMock()
        await shop.notify_arrivals(bot)
        bot.send_message.assert_not_called()
        res = await self.client.post("/api/quote", json=dict(request, color=marble["id"]),
                                     headers=self.headers(43))
        self.assertEqual(res.status, 200, await res.text())

    async def test_pink_marble_name_and_legacy_colour_hidden(self):
        response = await self.client.get("/api/catalog", headers=self.headers(42))
        self.assertEqual(response.status, 200)
        names = {item["name"] for item in (await response.json())["colors"]}
        self.assertIn("Розовый марбл", names)
        self.assertNotIn("Лиловый марбл", names)
        self.assertNotIn("Фиолетовый дымчатый", names)
        # A legacy stock row must retain its quantities when migrated.
        with database.get_connection() as connection:
            connection.execute("INSERT INTO colors(name,stock,is_black,incoming) VALUES(?,?,?,?)",
                               ("Лиловый марбл", 3, 0, 1))
            connection.commit()
        database.init_db()
        with database.get_connection() as connection:
            record = connection.execute("SELECT stock,incoming FROM colors WHERE name=?",
                                        ("Розовый марбл",)).fetchone()
            self.assertIsNotNone(record)
            self.assertEqual(record["stock"], 3)
            self.assertEqual(record["incoming"], 1)
        database.init_db()
        with database.get_connection() as connection:
            record = connection.execute("SELECT stock FROM colors WHERE name=?",
                                        ("Розовый марбл",)).fetchone()
            self.assertEqual(record["stock"], 3)

    async def test_manager_only_sees_canonical_night_colour(self):
        response = await self.client.get("/api/catalog", headers=self.headers(42))
        self.assertEqual(response.status, 200)
        names = {c["name"] for c in (await response.json())["colors"]}
        self.assertIn("Ночной переливающийся", names)
        self.assertNotIn("Русалка", names)

    async def test_out_of_stock_inquiry_persists_and_is_idempotent(self):
        response = await self.client.get("/api/catalog", headers=self.headers(43))
        catalog = await response.json()
        orange = next(p for p in catalog["colors"]
                      if p["name"] == "Оранжевый прозрачный")
        self.assertEqual(orange["stock"], 0)
        request = {
            "color": orange["id"], "contact": "@client",
            "consent_version": shop.CONSENT_VERSION, "request_id": str(uuid.uuid4())
        }
        first = await self.client.post(
            "/api/inquiries", json=request, headers=self.headers(43))
        self.assertEqual(first.status, 201, await first.text())
        inquiry_id = (await first.json())["id"]
        second = await self.client.post(
            "/api/inquiries", json=request, headers=self.headers(43))
        self.assertEqual(second.status, 200, await second.text())
        self.assertEqual((await second.json())["id"], inquiry_id)
        with database.get_connection() as db:
            count = db.execute(
                "SELECT COUNT(*) FROM shop_inquiries WHERE id=?", (inquiry_id,)
            ).fetchone()[0]
        self.assertEqual(count, 1)
        self.assertEqual(database.get_color(orange["id"])["stock"], 0)
        self.assertEqual((await self.client.get("/api/inquiries",headers=self.headers(43))).status,403)
        result=await self.client.get("/api/inquiries",headers=self.headers(42))
        self.assertEqual(result.status,200)
        entries=(await result.json())["inquiries"]
        self.assertEqual(entries[0]["contact"],"@client")
        self.assertNotIn("user_id",entries[0])
        path=f"/api/inquiries/{inquiry_id}/delete"
        self.assertEqual((await self.client.post(path,json={},headers=self.headers(43))).status,403)
        for _ in range(2):
            self.assertEqual((await self.client.post(path,json={},headers=self.headers(42))).status,200)
        result=await self.client.get("/api/inquiries",headers=self.headers(42))
        self.assertEqual((await result.json())["inquiries"],[])
        with database.get_connection() as db:
            row=db.execute("SELECT contact,deleted_at FROM shop_inquiries WHERE id=?",(inquiry_id,)).fetchone()
            self.assertEqual(row["contact"],"")
            self.assertIsNotNone(row["deleted_at"])
        retry=await self.client.post("/api/inquiries",json=request,headers=self.headers(43))
        self.assertEqual((await retry.json())["id"],inquiry_id)
        self.assertEqual(database.get_color(orange["id"])["stock"],0)

    async def test_palette_subscription_without_public_handle(self):
        headers = self.headers(43)
        catalog = await (await self.client.get("/api/catalog", headers=headers)).json()
        item = next(c for c in catalog["colors"] if c["stock"] == 0)
        data = dict(color=item["id"], via_telegram=True, arrival=True, request_id=str(uuid.uuid4()))
        url = "/api/inquiries"
        self.assertEqual((await self.client.post(url, json=data, headers=headers)).status, 400)
        data["consent_version"] = shop.CONSENT_VERSION
        first = await self.client.post(url, json=data, headers=headers)
        self.assertEqual(first.status, 201, await first.text())
        data.update(request_id=str(uuid.uuid4()), contact="@another", user_id=44)
        retry = await self.client.post(url, json=data, headers=headers)
        self.assertEqual(await first.json(), await retry.json())
        with database.get_connection() as db:
            rows = db.execute("SELECT user_id, contact, arrival FROM shop_inquiries WHERE color_id=?",
                              (item["id"],)).fetchall()
        self.assertEqual([tuple(r) for r in rows], [(43, "Telegram", 0)])
        self.assertEqual(database.get_color(item["id"])["stock"], 0)

    async def test_inquiry_rejects_available_colour(self):
        request = {"color": 1, "contact": "@client", "consent_version": shop.CONSENT_VERSION, "request_id": str(uuid.uuid4())}
        response = await self.client.post(
            "/api/inquiries", json=request, headers=self.headers(43))
        self.assertEqual(response.status, 409)

    async def test_checkout_uses_per_colour_price(self):
        with database.get_connection() as db, db:
            row = db.execute("SELECT id FROM colors WHERE name=?", ("Прозрачный",)).fetchone()
        self.assertIsNotNone(row)
        database.set_stock(row["id"], 2)
        params = self.params()
        params.update(color=row["id"], quantity=1, sleeve=False, label=False)
        response = await self.submit(params, files=False)
        self.assertEqual(response.status, 201, await response.text())
        order_id = (await response.json())["id"]
        with database.get_connection() as db:
            details = json.loads(db.execute(
                "SELECT details FROM shop_orders WHERE id=?", (order_id,)
            ).fetchone()["details"])
        self.assertEqual(details["unit_price"], 4400)
        self.assertEqual(details["total"], 4400)


    async def test_existing_order_keeps_its_agreed_price_after_catalogue_change(self):
        from unittest.mock import patch
        import colours
        params = self.params()
        params.update(quantity=1, sleeve=False, label=False)
        response = await self.submit(params, files=False)
        self.assertEqual(response.status, 201)
        order_id = (await response.json())["id"]
        color_name = database.get_color(params["color"])["name"]
        before = await self.client.get(f"/api/orders/{order_id}", headers=self.headers(42))
        original = await before.json()
        updated = dict(colours.record(color_name), price=99000)
        with patch.dict(colours.BY_NAME, {color_name: updated}):
            after = await self.client.get(f"/api/orders/{order_id}", headers=self.headers(42))
            saved = await after.json()
        self.assertEqual(saved["total"], original["total"])
        self.assertEqual(saved["unit_price"], original["unit_price"])

    async def test_current_physical_stock_and_incoming_colours(self):
        available={"Красный марбл": 10, "Прозрачный": 10,
                   "Голубой марбл": 10}
        incoming={
            "Синий прозрачный", "Оранжевый прозрачный",
            "Зелёный марбл", "Розовый «Барби»",
            "Фиолетовый марбл", "Ночной переливающийся",
            "Жёлтый прозрачный", "Красный прозрачный", "Древесный",
        }
        with database.get_connection() as db:
            rows=db.execute("SELECT name,stock,incoming FROM colors").fetchall()
        stock={r["name"]: r["stock"] for r in rows}
        flags={r["name"] for r in rows if r["incoming"]}
        for name, count in available.items():
            self.assertEqual(stock[name], count)
        self.assertEqual(stock["Чёрный"], 5)  # test setup changes the confirmed 10 to 5
        self.assertEqual(flags, incoming)
        for r in rows:
            if r["name"] not in available and r["name"] != "Чёрный":
                self.assertEqual(r["stock"], 0)

    async def test_restart_does_not_reset_revised_stock(self):
        with database.get_connection() as db, db:
            row=db.execute("SELECT id FROM colors WHERE name=?", ("Красный марбл",)).fetchone()
        database.set_stock(row["id"], 7)
        database.init_db()
        self.assertEqual(database.get_color(row["id"])["stock"], 7)

    async def test_incoming_is_not_orderable_and_is_first_out_of_stock(self):
        resp=await self.client.get("/api/catalog",headers=self.headers(43))
        self.assertEqual(resp.status,200)
        colors=(await resp.json())["colors"]
        upcoming=[r for r in colors if r["incoming"]]
        self.assertEqual(len(upcoming),9)
        self.assertTrue(all(r["stock"]==0 for r in upcoming))
        seen_unavailable=False
        for c in colors:
            if c["stock"]==0 and not c["incoming"]:
                seen_unavailable=True
            elif c["incoming"]:
                self.assertFalse(seen_unavailable)
        response=await self.submit(dict(self.params(),color=upcoming[0]["id"]),files=False)
        self.assertEqual(response.status,409)

    async def test_clear_colours_separated_across_grids(self):
        for qty, arriving in ((0, 1), (10, 0), (0, 0)):
            with database.get_connection() as db, db:
                db.execute("UPDATE colors SET stock=?,incoming=? WHERE name IN (?,?)",
                           (qty, arriving, "Синий прозрачный", "Жёлтый прозрачный"))
            rows = (await (await self.client.get("/api/catalog",headers=self.headers(43))).json())["colors"]
            groups = [0 if c["stock"] else 1 if c["incoming"] else 2 for c in rows]
            self.assertEqual(groups, sorted(groups))
            blue, yellow = [i for i, c in enumerate(rows) if c["atlas"] in (10, 29)]
            self.assertGreater(yellow-blue, 4)
            for width in (2,3,4):
                self.assertNotEqual(blue % width, yellow % width)

    async def test_stock_batch_is_atomic_and_manager_only(self):
        first = dict(color=1,previous=5,stock=0,incoming=True)
        second = dict(color=2,previous=0,stock=7)
        async def update(changes, uid=42):
            return (await self.client.post("/api/stock",json={"changes":changes},headers=self.headers(uid))).status
        self.assertEqual(await update([first,second],43),403)
        for edits in ([],[first,first],[first,dict(second,stock=-1)],[first,None]):
            self.assertEqual(await update(edits),400)
        database.set_stock(2,3)
        self.assertEqual(await update([first,second]),409)
        self.assertEqual(database.get_color(1)["stock"],5)
        self.assertEqual(database.get_color(2)["stock"],3)
        self.assertEqual(await update([first,dict(second,previous=3)]),200)
        self.assertEqual(database.get_color(1)["incoming"],1)
        self.assertEqual(database.get_color(2)["stock"],7)

    async def test_admin_can_mark_incoming_and_receive_stock(self):
        with database.get_connection() as db:
            row=db.execute("SELECT id,stock,incoming FROM colors WHERE name=?", ("Жёлтый",)).fetchone()
        self.assertEqual(row["stock"],0)
        resp=await self.client.post("/api/stock",json={
            "color":row["id"],"stock":0,"previous":0,
            "incoming":True,"previous_incoming":False,
        },headers=self.headers(42))
        self.assertEqual(resp.status,200,await resp.text())
        self.assertEqual(database.get_color(row["id"])["incoming"],1)
        resp=await self.client.post("/api/stock",json={
            "color":row["id"],"stock":10,"previous":0,
            "incoming":True,"previous_incoming":True,
        },headers=self.headers(42))
        self.assertEqual(resp.status,200,await resp.text())
        self.assertEqual(database.get_color(row["id"])["stock"],10)
        self.assertEqual(database.get_color(row["id"])["incoming"],0)


    async def test_music_plan_is_saved_for_manager(self):
        data = dict(self.params(), sleeve=False, label=False, rpm=45,
                    tracks_a="Первый трек\nВторой трек",
                    tracks_b="Финал", audio_link="https://example.com/my-audio")
        response = await self.submit(data, files=False)
        self.assertEqual(response.status, 201, await response.text())
        order_id = (await response.json())["id"]
        private = await self.client.get(
            f"/api/orders/{order_id}", headers=self.headers(42))
        self.assertEqual(private.status, 200)
        details = await private.json()
        self.assertEqual(details["rpm"], 45)
        self.assertEqual(details["tracklist_a"],
                         ["A1 — Первый трек", "A2 — Второй трек"])
        self.assertEqual(details["tracklist_b"], ["B1 — Финал"])
        self.assertEqual(details["audio_link"], "https://example.com/my-audio")

    async def test_invalid_music_options_do_not_reserve_stock(self):
        for invalid in ({"rpm": 78}, {"rpm": "45"},
                        {"audio_link": "file:///etc/passwd"},
                        {"tracks_a": "x" * 1001}):
            with self.subTest(invalid=invalid):
                data = dict(self.params(), sleeve=False, label=False, **invalid)
                response = await self.submit(data, files=False)
                self.assertEqual(response.status, 400, await response.text())
                self.assertEqual(database.get_color(1)["stock"], 5)

    async def test_original_supplied_photos_are_present(self):
        from pathlib import Path
        base=Path(__file__).resolve().parents[1]/"miniapp"/"assets"/"supplier"
        photos=sorted(base.glob("*.jpg"))
        self.assertEqual(len(photos),32)
        for image in photos:
            with self.subTest(image=image.name):
                data=image.read_bytes()
                self.assertTrue(data.startswith(b"\xff\xd8"), image.name)
                self.assertTrue(data.endswith(b"\xff\xd9"), image.name)
                self.assertGreater(len(data),30000)

    async def test_manager_link_is_returned_for_faq(self):
        previous = config.MANAGER_USERNAME
        try:
            config.MANAGER_USERNAME = "kroog_manager"
            response = await self.client.get("/api/catalog", headers=self.headers(43))
            self.assertEqual(response.status, 200)
            self.assertEqual((await response.json())["manager_url"], "https://t.me/kroog_manager")
            config.MANAGER_USERNAME = ""
            response = await self.client.get("/api/catalog", headers=self.headers(43))
            self.assertEqual(response.status, 200)
            self.assertEqual((await response.json())["manager_url"], "tg://user?id=42")
        finally:
            config.MANAGER_USERNAME = previous

    async def test_clean_ui_and_form_position(self):
        from pathlib import Path
        base=Path(__file__).resolve().parents[1]/"miniapp"
        page=(base/"index.html").read_text(encoding="utf-8")
        script=(base/"assets"/"shop.js").read_text(encoding="utf-8")
        self.assertLess(page.index('id="aboutNav"'),page.index('id="worksNav"'))
        self.assertNotIn('id="incomingSection"', page)
        self.assertIn('id="audioSetup"',page)
        self.assertNotIn('id="tracksA"',page)
        self.assertNotIn('id="sleeveFiles"',page)
        self.assertNotIn("brand-mascot",page)
        self.assertNotIn("brand-hero",page)
        self.assertNotIn("Твоя пластинка</h1>",page)
        self.assertNotIn(" ↗",page)
        self.assertIn("/assets/supplier/",script)
        self.assertNotIn("backgroundSize",script)
        self.assertIn('id="ambientBg"',page)
        self.assertTrue((base/"assets"/"white-violet-lines-hq.mp4").exists())
        self.assertTrue((base/"assets"/"white-violet-bg.png").exists())


if __name__ == "__main__":
    unittest.main()
