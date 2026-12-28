"""Integration tests with isolated, signed Mini App and website clients."""
import base64
import io
import subprocess
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import database
import recovery
import review_media
import shop
import test_miniapp
import test_website
import website


class ReviewTests(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = test_miniapp.MiniAppOrderTests.asyncTearDown
    headers = test_miniapp.MiniAppOrderTests.headers
    open_shop = test_website.BrowserTests.open_shop
    verify = test_website.BrowserTests.verify

    async def asyncSetUp(self):
        await test_miniapp.MiniAppOrderTests.asyncSetUp(self)
        shop.setup()
        with closing(database.get_connection()) as db, db:
            db.execute("""INSERT INTO shop_orders(id,user_id,request_id,color_id,quantity,details,paid_at,completed_at)
                          VALUES(1,111,'test',1,1,'{}',1,1)""")
            db.execute("INSERT INTO reviews(order_id,state) VALUES(1,'invited')")
        self.review = dict(name="Имя", body="Хорошо", rating=5, publish=True)
        self.photo = io.BytesIO()
        Image.new("RGB",(2048,1024)).save(self.photo,"JPEG")
        self.reply = "/api/reviews/1/reply"

    async def post(self, url, data, status=200, uid=42):
        r = await self.client.post(url, json=data, headers=self.headers(uid))
        self.assertEqual(r.status,status,await r.text())
        if status==200:
            return await r.json()

    async def moderate(self, decision):
        return await self.post("/api/reviews/1/moderate",{"decision":decision})

    async def feed(self, pending=0):
        r = await self.client.get("/api/reviews?pending="+str(pending),headers=self.headers(42 if pending else 112))
        return (await r.json())["items"]

    async def upload(self, keys, index, kind, body, status=200, uid=111, size=None, offset=0):
        headers = self.headers(uid) | {"X-Upload-Kind":kind, "X-Upload-Id":keys[index],
            "X-Upload-Offset":str(offset), "X-Review-Files":",".join(keys),
            "X-Upload-Size":str(size or len(body)),"Content-Type":"application/octet-stream"}
        r=await self.client.post("/api/review-upload/1",headers=headers,data=body)
        self.assertEqual(r.status,status,await r.text())

    async def test_reply_owner_only_on_both_platforms(self):
        await self.post("/api/reviews/1",self.review,uid=111)
        reply = {"body":"Спасибо!"}
        await self.post(self.reply,reply,409)
        await self.moderate("published")
        await self.post(self.reply,reply,403,uid=111)
        await self.post(self.reply,{"body":" "},400)
        await self.post(self.reply,{"body":"а"*2001},400)
        server,h=await self.open_shop()
        email="shop.owner@gmail.com"
        await self.verify(server,h,email)
        with patch.object(website,"OWNER_EMAIL",email):
            self.assertEqual((await server.post(self.reply,headers=h,json=reply)).status,404)
            pair=await self.post("/api/pair",{})
            self.assertEqual((await server.post("/api/pair",headers=h,json=pair)).status,200)
            wrong=h|{"Origin":"https://invalid.example"}
            self.assertEqual((await server.post(self.reply,headers=wrong,json=reply)).status,403)
            r=await server.post(self.reply,headers=h,json=reply)
            self.assertEqual(r.status,200,await r.text())
            original=(await r.json())["reply"]
            self.assertEqual((await self.feed())[0]["reply"],original)
            await self.post(self.reply,reply,409)
            edited=(await self.post(self.reply,{"body":"а"*2000,"revision":original["revision"]}))["reply"]
            self.assertEqual(edited["created"],original["created"])
            self.assertNotEqual(edited["revision"],original["revision"])
            self.assertEqual((await (await server.get("/api/reviews",headers=h)).json())["items"][0]["reply"],edited)
            await self.post(self.reply,{"delete":True,"revision":original["revision"]},409)
            await self.post(self.reply,{"delete":True,"revision":edited["revision"]},403,uid=112)
            await self.post(self.reply,{"delete":True,"revision":edited["revision"]})
            self.assertIsNone((await self.feed())[0]["reply"])
            await self.post(self.reply,reply)
            await self.moderate("delete")
            await self.post(self.reply,reply,409)
            with closing(database.get_connection()) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM review_replies").fetchone()[0],0)
                self.assertEqual(db.execute("SELECT active FROM promotions").fetchall()[0][0],1)

    async def test_full_size_mixed_media_auth_range_and_cleanup(self):
        keys = [uuid.uuid4().hex for _ in range(4)]
        video = Path(self.tmp.name)/"test.mp4"
        subprocess.run([review_media.ffmpeg(),"-loglevel","error","-f","lavfi","-i",
                        "testsrc2=size=480x360:rate=10","-t","0.5","-c:v","libx264",
                        "-threads","1",str(video)],check=True)
        for i in [0,2,3]:
            await self.upload(keys,i,"photo",self.photo.getvalue())
        body = video.read_bytes()
        for _ in range(2):
            await self.upload(keys,1,"video",body[:1000],size=len(body))
        await self.upload(keys,1,"video",body[1000:],size=len(body),offset=1000)
        await self.post("/api/reviews/1",self.review|{"media":keys},uid=111)
        self.assertEqual(await self.feed(),[])
        pending=(await self.feed(1))[0]
        self.assertEqual([x["kind"] for x in pending["media"]],["photo","video","photo","photo"])
        self.assertFalse(review_media.stage(1).exists())
        self.assertEqual(len([s for p,s in recovery.inventory(Path(self.tmp.name)/"app",review_media.root().parent)
                              if s.startswith("data/review-media/")]),4)
        for suffix in ["","?thumb=1"]:
            self.assertEqual((await self.client.get("/review-media/2"+suffix)).status,404)
            path="/api/review-photo/2"+suffix
            self.assertEqual((await self.client.get(path,headers=self.headers(111))).status,404)
            self.assertEqual((await self.client.get(path,headers=self.headers(42))).status,200)
        await self.moderate("published")
        item=(await self.feed())[0]
        self.assertNotIn("order_id",item)
        self.assertEqual(item["photos"],[1,3,4])
        for i,expected in [(1,(2048,1024)),(2,None)]:
            path="/review-media/"+str(i)
            thumb=await self.client.get(path+"?thumb=1")
            with Image.open(io.BytesIO(await thumb.read())) as im:
                self.assertLessEqual(max(im.size),256)
            if expected:
                with Image.open(io.BytesIO(await (await self.client.get(path)).read())) as im:
                    self.assertEqual(im.size,expected)
            else:
                r=await self.client.get(path,headers={"Range":"bytes=0-63"})
                self.assertEqual(r.status,206)
                self.assertEqual(r.content_type,"video/mp4")
                self.assertEqual(len(await r.read()),64)
        await self.moderate("delete")
        self.assertEqual((await self.client.get("/review-media/2")).status,404)
        self.assertFalse(list(review_media.root().glob("*.mp4")))
        self.assertFalse(list(review_media.root().glob("*.jpg")))

    async def test_upload_limits_and_rejection(self):
        keys=[uuid.uuid4().hex]
        await self.upload(keys,0,"photo",b"x",404,uid=112)
        await self.upload(keys,0,"photo",b"x",400,size=26*1024**2)
        await self.upload(keys,0,"video",b"x",400,size=101*1024**2)
        await self.upload(keys,0,"video",b"Not a movie",400)
        await self.post("/api/reviews/1",self.review|{"media":keys},400,111)
        await self.post("/api/reviews/1",self.review|{"media":keys*2},400,111)
        await self.post("/api/reviews/1",self.review|{"media":[uuid.uuid4().hex for _ in range(7)]},400,111)
        keys=[uuid.uuid4().hex]
        await self.upload(keys,0,"photo",self.photo.getvalue())
        await self.post("/api/reviews/1",self.review|{"media":keys},uid=111)
        await self.moderate("rejected")
        self.assertEqual((await self.client.get("/review-media/1")).status,404)
        self.assertFalse(list(review_media.root().glob("*.jpg")))

    async def test_legacy_photo(self):
        small=io.BytesIO()
        Image.new("RGB",(1440,720)).save(small,"JPEG")
        await self.post("/api/reviews/1",self.review|{"photos":[base64.b64encode(small.getvalue()).decode()]},uid=111)
        await self.moderate("published")
        self.assertEqual((await self.feed())[0]["media"],[{"id":1,"kind":"photo"}])
        for query,w in [("?thumb=1",256),("",1440)]:
            r=await self.client.get("/review-media/1"+query)
            self.assertEqual(Image.open(io.BytesIO(await r.read())).width,w)

    async def test_website_review_and_reward_for_exact_verified_buyer(self):
        import verification
        import account_links
        secret = b"v"*32
        app, h = await self.open_shop(secret)
        email = "buyer@example.org"
        uid = verification.email_user_id(verification.digest(secret,"email:"+email))
        with closing(database.get_connection()) as db, db:
            db.execute("""INSERT INTO shop_orders(id,user_id,request_id,color_id,quantity,details,paid_at)
                          VALUES(2,?,'web',1,1,'{}',1)""",(uid,))
        await self.post("/api/orders/2/complete",{})
        path="/api/reviews/2"
        self.assertEqual((await app.get(path,headers=h)).status,403)
        await self.verify(app,h,email)
        self.assertEqual((await app.get("/api/reviews/1",headers=h)).status,404)
        self.assertEqual((await (await app.get(path,headers=h)).json())["state"],"invited")
        key=uuid.uuid4().hex
        image=self.photo.getvalue()
        headers=h|{"X-Upload-Kind":"photo","X-Upload-Id":key,"X-Upload-Offset":"0",
                   "X-Review-Files":key,"X-Upload-Size":str(len(image))}
        r=await app.post("/api/review-upload/2",headers=headers,data=image)
        self.assertEqual(r.status,200,await r.text())
        r=await app.post(path,headers=h,json=self.review|{"media":[key]})
        self.assertEqual(r.status,200,await r.text())
        self.assertEqual((await self.feed(1))[0]["order_id"],2)
        await self.post(path+"/moderate",{"decision":"published"})
        profile=await (await app.get("/api/profile",headers=h)).json()
        self.assertEqual([(c["percent"],c["personal"]) for c in profile["codes"]],[(5,True)])
        with closing(database.get_connection()) as db, db:
            self.assertEqual(db.execute("SELECT user_id FROM promotions").fetchone()[0],uid)
            account_links.bind(db,111,uid,uid,sharing=True)
        await self.post("/api/reviews/1",self.review,409,111)
