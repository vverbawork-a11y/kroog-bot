import json
import unittest
from datetime import datetime, timezone

from sheets_sync import order_values, plan_updates, promo_values, sheet_date, validate_unit_costs, sync_once, SyncValidationError


def order(**changes):
    return dict(id=1, quantity=1, user_id=123456789, details=json.dumps({'total': 5500, 'contact': '=IMPORTXML("bad")'}),
                created_at='2027-01-01 22:00:00', paid_at=None, cancelled=0, cancel_reason=None) | changes


class SheetsSyncTests(unittest.TestCase):
    def test_invalid_credentials_report_fixed_reason_without_secret(self):
        from unittest.mock import patch
        with patch.dict("os.environ", {"GOOGLE_SHEETS_ID": "x"*30,
                                       "GOOGLE_SERVICE_ACCOUNT_JSON": "PRIVATE-INVALID-JSON"}):
            with self.assertRaisesRegex(SyncValidationError, "^invalid_service_account_json$"):
                sync_once()

    def test_retry_is_idempotent_and_writes_only_machine_columns(self):
        data = order()
        update = plan_updates([data], [])[0]
        self.assertEqual(update['range'], "'Заказы'!B8:H8")
        self.assertEqual(plan_updates([data], [update['values'][0]]), [])
        self.assertEqual(update['values'][0][2:4], ['', ''])
        self.assertNotIn('123456789', str(update))
        self.assertNotIn('IMPORTXML', str(update))

    def test_accounting_payload_excludes_customer_data_and_keeps_finances(self):
        data = order(user_id=987654321, details=json.dumps({
            'total': 5400, 'subtotal': 6000, 'discount_rub': 600,
            'contact': 'PRIVATE-CONTACT', 'user_id': 987654321,
            'name': 'PRIVATE-NAME', 'address': 'PRIVATE-ADDRESS',
            'audio_link': 'PRIVATE-AUDIO', 'tracklist_a': 'PRIVATE-TRACKLIST',
            'files': ['PRIVATE-FILE'], 'promo_code': 'FRIENDS',
            'promo_percent': 10, 'promo_applied': True,
        }))
        updates = plan_updates([data], [], [2812, 425, 119])
        self.assertEqual(updates[0]['values'][0][2:5], [6000, 600, 5400])
        self.assertEqual(updates[2]['values'][0], ['FRIENDS', .1, 'Применён', 600, 600])
        payload = json.dumps(updates)
        self.assertNotIn('PRIVATE-', payload)
        self.assertNotIn('987654321', payload)

    def test_cancellation_updates_existing_row_not_new_order(self):
        original = order_values(order())
        update = plan_updates([order(cancelled=1, cancel_reason='expired')], [original])[0]
        self.assertEqual(update['range'], "'Заказы'!B8:H8")
        self.assertEqual(update['values'][0][5], 'Отменён · истёк резерв')
        self.assertEqual(update['values'][0][6], '')

    def test_paid_cancellation_does_not_erase_payment(self):
        paid = int(datetime(2027, 1, 2, tzinfo=timezone.utc).timestamp())
        values = order_values(order(cancelled=1, cancel_reason='manager', paid_at=paid))
        self.assertEqual(values[6], sheet_date(paid))

    def test_reordered_rows_follow_ids_and_preserve_manual_cells(self):
        first, second = order(id=1), order(id=2)
        existing = [order_values(second), order_values(first)]
        updates = plan_updates([order(id=1, cancelled=1)], existing)
        self.assertEqual(updates[0]['range'], "'Заказы'!B9:H9")
        self.assertEqual(len(updates[0]['values'][0]), 7)

    def test_duplicate_ids_and_full_sheet_fail_closed(self):
        values = order_values(order())
        with self.assertRaises(ValueError):
            plan_updates([order()], [values, values])
        with self.assertRaises(ValueError):
            plan_updates([order(id=1001)], [[str(i)] for i in range(1, 1001)])

    def test_cost_snapshot_includes_quantity_and_printing(self):
        data = order(quantity=3, details=json.dumps({'total': 21000, 'sleeve': True, 'label': True}))
        updates = plan_updates([data], [], [2812, 425, 119])
        self.assertEqual(updates[1]['range'], "'Заказы'!Y8:AB8")
        self.assertEqual(updates[1]['values'][0], [3, 1, 1, 10068])
        self.assertEqual(updates[2]['range'], "'Заказы'!AD8:AH8")
        existing = updates[0]['values'][0] + [''] * 16 + updates[1]['values'][0] + [''] + updates[2]['values'][0]
        self.assertEqual(plan_updates([data], [existing], [3100, 500, 140]), [])
        cancelled = data | {'cancelled': 1, 'cancel_reason': 'expired'}
        result = plan_updates([cancelled], [existing], [3100, 500, 140])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['range'], "'Заказы'!B8:H8")
        self.assertEqual(result[0]['values'][0][5], 'Отменён · истёк резерв')

    def test_manual_row_without_order_id_is_not_overwritten(self):
        existing = [[''] * 7 + ['Физлицо']]
        updates = plan_updates([order()], existing, [2812, 425, 119])
        self.assertEqual(updates[0]['range'], "'Заказы'!B9:H9")
        self.assertEqual(updates[1]['range'], "'Заказы'!Y9:AB9")

    def test_cost_model_rejects_bad_assumptions(self):
        for invalid in ([0, 425, 119], [2812, -1, 119], [2812, float('nan'), 119],
                        [2812, '425', 119], [2812, 425]):
            with self.assertRaises(ValueError):
                validate_unit_costs(invalid)

    def test_promo_snapshot_records_actual_discount_and_nominal_rate(self):
        data = order(details=json.dumps({'total': 5400, 'promo_code': 'FRIENDS',
                                          'promo_percent': 10, 'promo_applied': True,
                                          'discount_source': 'promo', 'discount_rub': 600}))
        self.assertEqual(promo_values(data), ['FRIENDS', .10, 'Применён', 600, 600])
        changes = plan_updates([data], [], [2812, 425, 119])
        self.assertEqual(changes[2]['range'], "'Заказы'!AD8:AH8")
        self.assertEqual(changes[2]['values'][0], promo_values(data))

    def test_quantity_discount_beats_code_and_is_not_double_counted(self):
        data = order(details=json.dumps({'total': 27000, 'promo_code': 'FRIENDS',
                                          'promo_percent': 5, 'promo_applied': False,
                                          'discount_source': 'quantity', 'discount_rub': 3000}))
        self.assertEqual(promo_values(data), ['FRIENDS', .05, 'Не применён · скидка за тираж', 0, 3000])
        ordinary = order(details=json.dumps({'total': 27000, 'discount_rub': 3000}))
        self.assertEqual(promo_values(ordinary), ['', '', 'Без промокода', 0, 3000])

    def test_promo_snapshot_survives_expiry_and_old_incomplete_data(self):
        data = order(cancelled=1, cancel_reason='expired',
                     details=json.dumps({'total': 5400, 'promo_code': 'OLD', 'promo_percent': 10,
                                         'promo_applied': True, 'discount_rub': 600}))
        self.assertEqual(promo_values(data), ['OLD', .10, 'Применён', 600, 600])
        incomplete = order(details=json.dumps({'total': 5400, 'promo_code': 'OLD'}))
        self.assertEqual(promo_values(incomplete), ['OLD', '', 'Неизвестно', '', ''])

    def test_moscow_date_crosses_midnight(self):
        result = sheet_date('2027-01-01 22:00:00')
        expected = (datetime(2027, 1, 2, 1) - datetime(1899, 12, 30)).total_seconds()/86400
        self.assertEqual(result, expected)
