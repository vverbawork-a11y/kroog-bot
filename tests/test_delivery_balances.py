import json
import os
import unittest
import uuid
from contextlib import closing
from datetime import date, datetime
from unittest.mock import AsyncMock, patch

import database
import delivery_balances as funding
import finance
import ozon_delivery
import test_miniapp as fixtures


class FundingTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.MiniAppOrderTests.asyncSetUp
    asyncTearDown = fixtures.MiniAppOrderTests.asyncTearDown
    headers = fixtures.MiniAppOrderTests.headers

    def order(self, carrier, cost=25000, paid=1, pickup=0, cancelled=0, completed=None):
        detail = {"total": 6200, "cdek_fee" if carrier == "cdek" else "oz_fee": cost}
        if carrier == "postal":
            detail["carrier"] = carrier
        with closing(database.get_connection()) as db, db:
            return db.execute("""INSERT INTO shop_orders
                (user_id,request_id,color_id,quantity,details,paid_at,pickup,cancelled,completed_at)
                VALUES(43,?,1,1,?,?,?,?,?)""",
                (uuid.uuid4().hex, json.dumps(detail), paid, pickup, cancelled, completed)).lastrowid

    async def post(self, op="status", uid=42, **fields):
        return await self.client.post("/api/delivery-balances", headers=self.headers(uid), json=dict(op=op, **fields))

    async def test_night_orders_no_private_messages(self):
        for _ in range(20):
            self.order("postal")
        self.order("postal", paid=None)
        self.order("postal", cancelled=1)
        self.order("postal", pickup=1)
        self.order("postal", completed=1)
        self.order("cdek", 20050)
        with patch("postal_checkout.connected", return_value=True), patch("postal_checkout.call",
                new=AsyncMock(return_value={"balance": 100000, "work-with-balance": True})) as provider:
            self.assertEqual((await self.post(uid=43)).status, 403)
            provider.assert_not_called()
            r = await self.post()
            self.assertEqual(r.status, 200, await r.text())
            data = await r.json()
            self.assertEqual(data["notice"], "Почта России · пополнить на 4 000 ₽")
            self.assertIn("20 зак. на 5 000 ₽", data["text"])
            self.assertIn("200,50 ₽", data["text"])
            provider.assert_awaited_once_with("GET", "/1.0/counterpart/balance")
            self.assertIn("no-store", r.headers["Cache-Control"])

    async def test_ledger_is_not_an_available_balance(self):
        for _ in range(20):
            self.order("ozon")
        with patch.object(funding, "ozon", return_value=funding.Reading(100000, "Отчёт Seller", True)):
            data = await (await self.post()).json()
            self.assertIn("Разница по отчёту · 4 000 ₽", data["text"])
            self.assertEqual(data["notice"], "Ozon Доставка · сверить")
        data = await (await self.post()).json()
        self.assertIn("5 000 ₽", data["text"])
        self.assertNotIn("Пополнить ·", data["text"])
        self.assertIn("сверить", data["notice"])

    async def test_paid_against_updated_quote_and_exclusions(self):
        sent, hidden, refunded, fulfilled, pending, first, no_fee = [self.order("ozon") for _ in range(7)]
        self.order("postal", 0)
        with closing(database.get_connection()) as db, db:
            db.execute("INSERT INTO order_progress(order_id,stage,changed) VALUES(?,'sent',1)", (sent,))
            db.execute("INSERT INTO hidden_orders VALUES(?,1)", (hidden,))
            db.execute("INSERT INTO finance_orders(ref,refund) VALUES(?,620000)", (refunded,))
            db.execute("INSERT INTO finance_orders(ref,freight) VALUES(?,18450)", (first,))
            for ref, state in ((fulfilled, "delivered"), (pending, "approved"), (no_fee, "created")):
                db.execute("INSERT INTO oz_shipping(ref,recipient,idem,packages) VALUES(?,?,?,?)",
                           (ref, b"encrypted", str(ref), json.dumps([{"status": state}])))
            n = funding.needs(db)
            self.assertEqual(n["ozon"], funding.Need(2, 43450, 1, 25000))
            self.assertEqual(n["postal"].unknown, 1)

    async def test_missing_and_stale_are_not_zero(self):
        today = date(2026, 12, 22)
        self.assertIsNone(funding.postal_reading({"balance": 123, "balance-date": "2026-12-21"}, today).amount)
        self.assertIsNone(funding.postal_reading({"balance": 0, "work-with-balance": False}, today).amount)
        self.assertEqual(funding.postal_reading({"balance": 0, "balance-date": today.isoformat()}, today).amount, 0)
        with self.assertRaises(ValueError):
            funding.postal_reading({"balance": True}, today)
        self.order("postal")
        with patch.object(funding, "postal", side_effect=ValueError("secret")):
            data = await funding.report(datetime.now(finance.MSK))
            self.assertNotIn("secret", data["text"])
            self.assertIn("сверить", data["notice"])
            self.assertNotIn("Пополнить ·", data["text"])

    async def test_verify_before_store_and_disconnect(self):
        fields = dict(seller_id="12345", seller_key="example-test-key", confirmed=True)
        with patch.dict(os.environ, KROOG_WEB_SECRET="X"*40):
            ozon_delivery.save({"client_id": "delivery", "client_secret": "other-example"})
            self.assertEqual((await self.post("connect", uid=43, **fields)).status, 403)
            self.assertEqual((await self.post("connect", **(fields | {"confirmed":False}))).status, 400)
            with patch.object(funding, "seller_account", side_effect=PermissionError("secret")):
                r = await self.post("connect", **fields)
                self.assertEqual(r.status, 409)
                self.assertFalse(funding.seller_path().exists())
            with patch.object(funding, "seller_account", return_value=funding.Reading(1000, "Отчёт Seller", True)):
                self.assertEqual((await self.post("connect", **fields)).status, 200)
                self.assertNotIn(fields["seller_key"].encode(), funding.seller_path().read_bytes())
                self.assertEqual(funding.seller_path().stat().st_mode & 0o777, 0o600)
                self.assertNotIn(fields["seller_key"], await (await self.post()).text())
                ozon_delivery.save({"client_id": "new"})
                self.assertIsNone((await funding.ozon(date.today())).amount)
                self.assertEqual((await self.post("disconnect")).status, 200)
                self.assertFalse(funding.seller_path().exists())
                self.assertTrue(ozon_delivery.path().exists())

    def test_currency(self):
        data = {"total": {"closing_balance": {"value": "12.35", "currency_code": "RUB"}}}
        self.assertEqual(funding.closing_amount(data), 1235)
        data["total"]["closing_balance"]["currency_code"] = "USD"
        with self.assertRaises(ValueError):
            funding.closing_amount(data)
