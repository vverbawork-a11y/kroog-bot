"""A recovery drill against an in-memory object store. No customer data or network."""
import asyncio
import importlib.util
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp import web

import database
import offsite
import recovery
import shop


class CloudTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data = self.root / "live"
        self.data.mkdir()
        self.db = self.data / "store.db"
        self.key = "s"*40
        self.enterContext(patch.dict(os.environ, KROOG_WEB_SECRET=self.key))
        self.enterContext(patch.object(database, "DB_PATH", str(self.db)))
        self.enterContext(patch.multiple(offsite, _TASK=None, _last_request=0, _retry_at=0, _error=""))
        self.enterContext(patch.multiple(recovery, _failed=False, _busy=False))
        self.config = {"bucket":"test-kroog-only", "access":"mock-access-id", "secret":"mock-secret-value"}
        self.s3 = MagicMock()
        self.s3.get_bucket_acl.return_value = {"Grants":[]}
        self.s3.get_bucket_versioning.return_value = {}
        self.rule = {"Status":"Enabled", "Filter":{"Prefix":"kroog/"}, "Expiration":{"Days":7}}
        self.s3.get_bucket_lifecycle_configuration.return_value = {"Rules":[self.rule]}

    def test_bucket_checks(self):
        offsite.check_bucket(self.s3, self.config["bucket"])
        for rule in ({"Status":"Disabled"}, {"Expiration":{"Days":8}}, {"Filter":{"Prefix":"other/"}},
                     {"Filter":{"Tag":{"Key":"k","Value":"v"}}}, {"Expiration":{"Days":1}}):
            self.s3.get_bucket_lifecycle_configuration.return_value = {"Rules":[self.rule | rule]}
            with self.assertRaises(offsite.SetupError):
                offsite.check_bucket(self.s3, self.config["bucket"])
        self.s3.get_bucket_lifecycle_configuration.return_value = {"Rules":[self.rule]}
        self.s3.get_bucket_versioning.return_value = {"Status":"Enabled"}
        with self.assertRaises(offsite.SetupError):
            offsite.check_bucket(self.s3, self.config["bucket"])
        self.s3.get_bucket_versioning.return_value = {}
        self.s3.get_bucket_acl.return_value = {"Grants":[{"Grantee":{"Type":"Group"}}]}
        with self.assertRaises(offsite.SetupError):
            offsite.check_bucket(self.s3, self.config["bucket"])
        self.s3.upload_file.assert_not_called()

    def test_exact_expiry_scope(self):
        base = {"Status": "Enabled", "Expiration": {"Days": 7}}
        prefix = {"Prefix": "kroog/"}
        for scope in (prefix, {"Filter": prefix}, {"Filter": {"And": prefix}},
                      {"Filter": {"And": dict(prefix, Tags=[])}}):
            with self.subTest(scope=scope):
                offsite.check_expiry([base | scope, {"Status": "Disabled"}])
        for scope in ({}, {"Prefix": ""}, {"Filter": {}}, {"Filter": {"Prefix": "kroog"}},
                      {"Filter": {"And": {}}}, {"Filter": {"And": {"Prefix": "other/"}}},
                      {"Filter": {"And": dict(prefix, Tags=[{"Key": "test", "Value": "1"}])}},
                      {"Filter": {"And": dict(prefix, ObjectSizeGreaterThan=0)}},
                      {"Filter": dict(prefix, ObjectSizeLessThan=1024)},
                      {"Filter": dict(prefix, And=prefix)}, {"Filter": prefix, "Prefix": "other/"},
                      dict(prefix, Transitions=[{"Days": 1}]), dict(prefix, Expiration={"Date": "test"})):
            with self.subTest(scope=scope), self.assertRaises(offsite.SetupError):
                offsite.check_expiry([base | scope])
        with self.assertRaises(offsite.SetupError):
            offsite.check_expiry([self.rule, self.rule])

    def test_bad_credentials(self):
        self.assertEqual(offsite.credentials(self.config), self.config)
        for bucket in ["a/b","https://example.com","a.b", "../db", ""]:
            with self.assertRaises(web.HTTPBadRequest):
                offsite.credentials(self.config | dict(bucket=bucket))
        with self.assertRaises(web.HTTPBadRequest):
            offsite.credentials(self.config | dict(secret=None))

    async def test_only_manager_and_no_keys_in_response(self):
        with patch.object(shop,"is_manager",return_value=False), self.assertRaises(web.HTTPForbidden):
            await recovery.handle({})
        self.assertFalse(offsite.status()["connected"])
        offsite.save(self.config | dict(stamp=1,size=5,name="sample",verified=2))
        with patch.object(shop,"admin"), patch.object(shop,"payload",AsyncMock(return_value={"op":"list"})):
            response = await recovery.handle({})
            self.assertTrue(json.loads(response.body)["cloud"]["connected"])
            self.assertEqual(response.headers["Cache-Control"], "private, no-store")
            for key in ("access","secret"):
                self.assertNotIn(self.config[key],response.text)
                self.assertNotIn(self.config[key].encode(),offsite.path().read_bytes())
        self.assertEqual(offsite.path().stat().st_mode & 0o777,0o600)
        offsite.request("cloud-off",{})
        self.assertFalse(offsite.path().exists())

    async def test_download_validate_restore(self):
        database.init_db()
        shop.setup()
        app = self.root/"source"
        (app/"miniapp").mkdir(parents=True)
        for name in ("main.py","recovery.py","miniapp/index.html"):
            (app/name).write_text(name)
        asset = self.data/"uploads"/"90"/"print.jpg"
        asset.parent.mkdir(parents=True)
        asset.write_bytes(b"test-print")
        with closing(database.get_connection()) as db,db:
            details = {"files":{"front":{"stored":asset.name,"size":10}}}
            db.execute("INSERT INTO shop_orders(id,user_id,request_id,color_id,quantity,details) VALUES(90,2,'demo',1,1,?)",
                       (json.dumps(details),))
        offsite.save(self.config | dict(stamp=1,size=5,name="old",verified=2))
        snapshot = recovery.create(self.db,app,self.key.encode())
        remote = self.root / "object.kroog"

        def put(s3,bucket,source):
            self.assertEqual(bucket,self.config["bucket"])
            remote.write_bytes(source.read_bytes())
            s3.get_object.return_value = {"Body":BytesIO(remote.read_bytes()),"ContentLength":remote.stat().st_size}

        with patch.object(offsite,"client",return_value=self.s3):
            offsite.replicate(self.config,snapshot,put)
            self.s3.get_object.assert_called_once_with(Bucket=self.config["bucket"],Key="kroog/"+snapshot.name)
            self.assertTrue(offsite.status()["healthy"])
            previous = offsite.path().read_bytes()
            size = remote.stat().st_size
            self.s3.get_object.return_value = {"Body":BytesIO(b"x"*size),"ContentLength":size}
            with self.assertRaises(offsite.SetupError):
                offsite.replicate(self.config,snapshot,lambda *_:None)
            self.assertEqual(previous,offsite.path().read_bytes())
        snapshot.unlink()
        restored = self.root / "restored"
        recovery.restore(remote,self.key.encode(),restored)
        self.assertEqual((restored/"data/uploads/90/print.jpg").read_bytes(),asset.read_bytes())
        self.assertFalse((restored/"data/.kroog-offsite.enc").exists())
        with closing(sqlite3.connect(restored/"data/kroog.db")) as db:
            self.assertEqual(db.execute("SELECT quantity FROM shop_orders WHERE id=90").fetchone(),(1,))

    async def test_daily_and_retries(self):
        today = 20500*86400-10800
        auto = Path(f"auto-{today}-aaaaaaaaaaaa.kroog")
        with patch.object(offsite,"time") as clock, patch.object(recovery,"archives",return_value=[(today,auto)]), \
             patch.object(offsite,"copy",new_callable=AsyncMock) as run:
            clock.time.return_value = today+60
            offsite.tick()
            run.assert_not_called()
            offsite.save(self.config | dict(stamp=today-1,size=5,name="old",verified=today-1))
            offsite._retry_at = today+90
            offsite.tick()
            run.assert_not_called()
            clock.time.return_value = today+120
            offsite.tick()
            offsite.tick()
            await offsite._TASK
            run.assert_awaited_once_with(offsite.read(),auto)
            offsite.save(self.config | dict(stamp=today,size=5,name=auto.name,verified=today+1))
            offsite.tick()
            run.assert_called_once()

    async def test_failed_setup_never_touches_local_archives(self):
        self.s3.get_bucket_lifecycle_configuration.return_value = {"Rules":[]}
        with patch.object(offsite,"client",return_value=self.s3), patch.object(recovery,"run",new_callable=AsyncMock) as local:
            offsite.request("cloud-connect",self.config)
            await offsite._TASK
            self.assertFalse(offsite.status()["connected"])
            self.assertIn("7 дней",offsite.status()["error"])
            local.assert_not_called()
            self.s3.upload_file.assert_not_called()

    @unittest.skipUnless(importlib.util.find_spec("boto3"),"SDK installed during deployment")
    def test_sdk(self):
        with closing(offsite.client(self.config)) as s3:
            self.assertEqual(s3.meta.endpoint_url,offsite.ENDPOINT)
            self.assertEqual(s3.meta.region_name,"ru-central1")
