"""Offline checks for customer delivery choices and opt-in notices."""
import json
import tempfile
import time
import unittest
import uuid
from contextlib import closing
from unittest.mock import patch,AsyncMock

from aiohttp import web
import cdek
import config
import database
import shop
import verification


class Request(dict):
    method="POST"
    content_type="application/json"

    def __init__(self,body,uid=42):
        super().__init__(uid=uid)
        self.body=body
        self.match_info={}

    async def json(self):
        return self.body


class Checkout(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for obj,key,value in [(database,"DB_PATH",folder.name+"/shop.db"),(config,"ADMIN_ID",1),
                              (shop,"identity",lambda r:dict(id=r["uid"]))]:
            self.enterContext(patch.object(obj,key,value))
        database.init_db()
        shop.setup()
        shop.setup()
        with closing(database.get_connection()) as db,db:
            db.execute("UPDATE colors SET stock=3 WHERE id=1")

    async def test_cdek(self):
        point=dict(city="Москва",address="Пункт",code="M1",low=0,kg=1)
        self.enterContext(patch.object(cdek,"_points",{"M1":point}))
        self.enterContext(patch.object(cdek,"_timestamp",time.time()))
        data=dict(color=1,quantity=1,label=False,sleeve=False,rush=False,contact="tester",
                  consent_version=shop.CONSENT_VERSION,request_id=str(uuid.uuid4()),cdek_point="bad")
        with self.assertRaises(web.HTTPConflict):
            await shop.place(Request(data))
        data["cdek_point"]="M1"
        ref=json.loads((await shop.place(Request(data))).body)["id"]
        with closing(database.get_connection()) as db,db:
            row=db.execute("SELECT * FROM live_orders WHERE id=?",(ref,)).fetchone()
            shop.apply_payment(db,row)
        req=Request({})
        req.match_info={"id":str(ref)}
        req.method="GET"
        result=json.loads((await shop.customer_delivery(req)).body)
        self.assertEqual(result["preferred"]["code"],"M1")
        self.assertIsNone(result["fields"])

    async def test_restock(self):
        with closing(database.get_connection()) as db,db:
            db.execute("UPDATE colors SET stock=0 WHERE id=1")
        data=dict(color=1,arrival=True,contact="tester",consent_version=shop.CONSENT_VERSION,
                  request_id=str(uuid.uuid4()))
        one=await shop.inquiry(Request(data))
        two=await shop.inquiry(Request(dict(data,request_id=str(uuid.uuid4()))))
        self.assertEqual(one.body,two.body)
        visitor=Request(dict(data,contact="mail@example.org"),-(1<<61)-4)
        visitor["web_guest"]=visitor["uid"]
        with self.assertRaises(web.HTTPForbidden):
            await shop.inquiry(visitor)
        visitor["email_matches"]=lambda address:address=="mail@example.org"
        await shop.inquiry(visitor)
        bot=AsyncMock()
        with patch.object(verification,"mail_message") as mail:
            await shop.notify_arrivals(bot)
            bot.send_message.assert_not_called()
            mail.assert_not_called()
            with closing(database.get_connection()) as db,db:
                db.execute("UPDATE colors SET stock=1 WHERE id=1")
            await shop.notify_arrivals(bot)
            await shop.notify_arrivals(bot)
            bot.send_message.assert_awaited_once()
            mail.assert_called_once()
            self.assertEqual(bot.send_message.call_args.args[0],42)
            self.assertEqual(mail.call_args.args[0],"mail@example.org")
