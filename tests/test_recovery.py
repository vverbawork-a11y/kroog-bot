"""Recovery drill uses an isolated SQLite volume and no external services."""
import asyncio
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from unittest.mock import patch

from aiohttp import web
from cryptography.exceptions import InvalidTag
import database
import recovery
import delivery_balances
import postal_setup
import cdek_setup
import shop


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.app=self.root/"source"
        (self.app/"miniapp").mkdir(parents=True)
        for name in ("main.py","recovery.py","miniapp/index.html","config_local.py"):
            (self.app/name).write_text(name)
        self.data=self.root/"live"
        self.data.mkdir()
        self.db=self.data/"shop.db"
        self.enterContext(patch.object(database,"DB_PATH",str(self.db)))
        self.secret=b"s"*40
        database.init_db()
        shop.setup()
        self.assets=self.data/"uploads/123"
        self.assets.mkdir(parents=True)
        (self.assets/"label_a.png").write_bytes(b"test")
        with patch.dict("os.environ",{"KROOG_WEB_SECRET":self.secret.decode()}):
            cdek_setup.save(dict(client_id="sample",client_secret="sample_secret"))
            delivery_balances.save_seller(dict(client_id="123",key="test_only"))
            postal_setup.save({"offices":["101000"]})
        with closing(database.get_connection()) as db,db:
            db.execute("PRAGMA journal_mode=WAL")
            fields={"files":{"label_a":{"stored":"label_a.png","size":4}}}
            db.execute("""INSERT INTO shop_orders(id,user_id,request_id,color_id,quantity,details)
                         VALUES(123,1,'opaque',1,1,?)""",(json.dumps(fields),))

    def test_roundtrip(self):
        with closing(database.get_connection()) as db:
            db.execute("UPDATE colors SET stock=57 WHERE id=1")
            db.commit()
            archive=recovery.create(self.db,self.app,self.secret)
            db.execute("UPDATE colors SET stock=59 WHERE id=1")
            db.commit()
            dest=self.root/"restore"
            recovery.restore(archive,self.secret,dest)
            self.assertEqual(db.execute("SELECT stock FROM colors WHERE id=1").fetchone()[0],59)
        with closing(sqlite3.connect(dest/"data/kroog.db")) as db:
            self.assertEqual(db.execute("SELECT stock FROM colors WHERE id=1").fetchone()[0],57)
        self.assertEqual((dest/"data/uploads/123/label_a.png").read_bytes(),b"test")
        self.assertEqual((dest/"data/.kroog-postal.enc").read_bytes(),(self.data/".kroog-postal.enc").read_bytes())
        self.assertEqual((dest/"data/.kroog-cdek.enc").read_bytes(),cdek_setup.path().read_bytes())
        self.assertEqual((dest/"data/.kroog-ozon-finance.enc").read_bytes(),delivery_balances.seller_path().read_bytes())
        self.assertFalse((dest/"app/config_local.py").exists())
        self.assertNotIn(b"miniapp/index.html",archive.read_bytes())
        with self.assertRaises(FileExistsError):
            recovery.restore(archive,self.secret,self.data)
        with self.assertRaises(InvalidTag):
            recovery.restore(archive,b"x"*40)
        blob=bytearray(archive.read_bytes())
        blob[90]^=1
        archive.write_bytes(blob)
        with self.assertRaises(InvalidTag):
            recovery.restore(archive,self.secret,self.root/"broken")
        self.assertFalse((self.root/"broken").exists())

    def test_missing_order_asset_preserves_previous(self):
        archive=recovery.create(self.db,self.app,self.secret)
        (self.assets/"label_a.png").unlink()
        with self.assertRaises(ValueError):
            recovery.create(self.db,self.app,self.secret)
        self.assertEqual([p for t,p in recovery.archives(archive.parent)],[archive])
        recovery.restore(archive,self.secret)

    def test_permissions_and_rotation(self):
        with patch.object(shop,"is_manager",return_value=False),self.assertRaises(web.HTTPForbidden):
            asyncio.run(recovery.handle({}))
        now=int(time.time())
        for i in range(45):
            (self.root/f"auto-{now-i*21600}-aaaaaaaaaaaa.kroog").touch()
        recovery.rotate(self.root,now)
        history=recovery.archives(self.root)
        self.assertTrue(9<=len(history)<=11)
        self.assertTrue(all(now-stamp<7*86400 for stamp,_ in history))
