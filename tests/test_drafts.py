"""Private cross-channel access on temporary SQLite, without mail or Telegram I/O."""
import os
import time
import unittest
from unittest.mock import patch
from contextlib import closing
import account_links
import database
import drafts
import shop
import test_website
import verification


class SharedProfileTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=test_website.BrowserTests.asyncSetUp
    asyncTearDown=test_website.BrowserTests.asyncTearDown
    headers=test_website.BrowserTests.headers
    params=test_website.BrowserTests.params
    open_shop=test_website.BrowserTests.open_shop
    verify=test_website.BrowserTests.verify
    secret=b"k"*40
    email="buyer@example.org"

    async def both(self):
        env=patch.dict(os.environ,KROOG_WEB_SECRET=self.secret.decode())
        env.start()
        self.addCleanup(env.stop)
        self.server,h=await self.open_shop(self.secret)
        self.assertEqual((await self.server.get("/api/drafts",headers=h)).status,403)
        await self.verify(self.server,h,self.email)
        self.h=await self.scope(self.server,h)
        self.t=await self.scope(self.client,self.headers(43))

    async def scope(self,server,headers):
        data=await (await server.get("/api/catalog",headers=headers)).json()
        return headers|{"X-Draft-Space":data["draft_space"]}

    async def link(self):
        with patch("verification.send_pair") as mail:
            send=await self.client.post("/api/link-email/send",headers=self.t,json={"contact":self.email})
            self.assertEqual(send.status,200,await send.text())
            code=mail.call_args.args[1]
        async def submit(headers,email=self.email):
            return await self.client.post("/api/link-email/check",headers=headers,json={"contact":email,"code":code})
        self.assertEqual((await submit(self.headers(44))).status,400)
        self.assertEqual((await submit(self.t,"buyer+alias@example.org")).status,400)
        r=await submit(self.t)
        self.assertEqual(r.status,200,await r.text())
        self.assertFalse(r.cookies)
        self.assertEqual((await submit(self.t)).status,400)

    async def test_link_from_mini_shares_history_not_billing_or_mutation(self):
        await self.both()
        a=await self.client.post("/api/orders",headers=self.t,json=self.params())
        b=await self.server.post("/api/orders",headers=self.h,json=self.params()|dict(contact=self.email))
        self.assertEqual((a.status,b.status),(201,201))
        first,second=(await a.json())["id"],(await b.json())["id"]
        async def profile(server,h,suffix=""):
            return await (await server.get("/api/profile"+suffix,headers=h)).json()
        self.assertEqual((await profile(self.client,self.t))["count"],2)
        await self.link()
        for server,headers in ((self.server,self.h),(self.client,self.t)):
            page=await profile(server,headers)
            self.assertTrue(page["shared"])
            self.assertEqual(page["count"],4)
            self.assertEqual([x["id"] for x in page["orders"]],[second,first])
            self.assertEqual([x["id"] for x in (await profile(server,headers,"?before="+str(second)))["orders"]],[first])
            external,=[x for x in page["orders"] if x["external"]]
            self.assertFalse(set(external)&{"payment_url","contact","delivery_form","oz","files","address"})
            r=await server.post("/api/orders/"+str(external["id"])+"/withdraw",headers=headers,json={})
            self.assertEqual(r.status,404)
        self.assertEqual((await profile(self.client,self.headers(44)))["orders"],[])
        self.assertEqual((await self.server.post("/api/link-email/send",headers=self.h,json={})).status,404)
        self.assertEqual((await self.client.post("/api/link-email/send",json={})).status,401)

    async def test_full_link_from_site_and_explicit_upgrade(self):
        await self.both()
        code=await (await self.client.post("/api/pair",headers=self.t,json={})).json()
        self.assertEqual((await self.server.post("/api/pair",headers=self.h,json=code)).status,200)
        page=await (await self.client.get("/api/profile",headers=self.t)).json()
        self.assertTrue(page["linked"])
        self.assertFalse(page["shared"])
        url="/api/telegram-link"
        result=await (await self.server.post(url,headers=self.h,json={"action":"begin","sharing":True})).json()
        token=result["token"]
        with closing(database.get_connection()) as db,db:
            self.assertTrue(account_links.approve(db,token,43,"buyer"))
            self.assertFalse(account_links.shared(db,43))
        reply=await self.server.post(url,headers=self.h|{"X-Kroog-Link":token},json={"action":"confirm"})
        self.assertTrue((await reply.json())["shared"])
        shop.setup()
        self.assertTrue((await (await self.client.get("/api/profile",headers=self.t)).json())["shared"])

    async def test_binary_draft_permissions_versions_and_expiry(self):
        await self.both()
        file,ref="c"*32,"b"*32
        audio=b"RIFF"+b"test"*100
        async def put(offset,body):
            return await self.client.post("/api/drafts/file",data=body,headers=self.t|{
              "X-File-Id":file,"X-File-Offset":str(offset),"X-File-Size":str(len(audio))})
        self.assertEqual((await put(0,audio[:16])).status,200)
        self.assertEqual((await put(0,audio[:16])).status,200)
        self.assertEqual((await put(17,audio[17:])).status,409)
        project=dict(idx=31,rpm=45,kit=0,paper=0,panel="1",side=1,positions=[0,0],
            items=[dict(color=1,quantity=2)],musicUrl="",art=[[None,None],[None,None]],
            settings=[dict(gap=2),dict(gap=2)],
            queues=[[],[dict(duration=12,file=dict(id=file,size=len(audio),type="audio/wav",name="A.wav"))]])
        data=dict(id=ref,revision=0,project=project,manual=True)
        async def save(client,h,payload):
            return await client.post("/api/drafts/save",headers=h,json=payload)
        self.assertEqual((await save(self.client,self.t,data)).status,409)
        self.assertEqual((await put(16,audio[16:])).status,200)
        self.assertEqual((await save(self.client,self.t,data)).status,200)
        url="/api/drafts/"+ref
        self.assertEqual((await self.server.get(url,headers=self.h)).status,404)
        self.assertEqual((await self.server.get(url,headers=self.h|{"X-Draft-Space":self.t["X-Draft-Space"]})).status,403)
        other=await self.scope(self.client,self.headers(44))
        self.assertEqual((await save(self.client,other,data|dict(id="f"*32))).status,409)
        await self.link()
        listing=await (await self.server.get("/api/drafts",headers=self.h)).json()
        self.assertEqual(listing["drafts"][0]["id"],ref)
        self.assertEqual((await (await self.server.get(url,headers=self.h)).json())["project"],project)
        response=await self.server.get(url+"/"+file,headers=self.h)
        self.assertEqual(await response.read(),audio)
        self.assertIn("no-store",response.headers["Cache-Control"])
        self.assertEqual((await self.client.get(url+"/"+file,headers=other)).status,404)
        project["rpm"]=100/3
        self.assertEqual((await save(self.server,self.h,data|dict(revision=1))).status,200)
        self.assertEqual((await save(self.client,self.t,data|dict(revision=1))).status,409)
        self.assertEqual((await self.server.post("/api/drafts/remove",headers=self.h,json=dict(id=ref,revision=2))).status,200)
        self.assertEqual((await self.client.get(url,headers=self.t)).status,404)
        self.assertEqual((await save(self.client,self.t,data|dict(id="e"*32))).status,200)
        with closing(database.get_connection()) as db,db:
            drafts.cleanup(db,int(time.time())+drafts.LIFETIME+1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM studio_drafts").fetchone()[0],0)
            self.assertFalse((drafts.root()/file).exists())
