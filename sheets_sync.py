"""Optional one-way, retryable order mirror. Google never controls bot state.

B:H, Y:AB and AD:AH belong to this worker; I:Q are manager inputs.
R:X and AC are spreadsheet formulas. The estimate in AB is a per-order snapshot.
One worker per bot/database. IDs, not row offsets, identify existing orders.
"""
import asyncio
import json
import logging
import math
import os
import re
from contextlib import closing, suppress
from datetime import datetime, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

import database

FIRST_ROW = 8
LAST_ROW = 1007
HEADERS = ['№ заказа', 'Создан (Москва)', 'До скидок, ₽', 'Скидка заказа, ₽',
           'Товар, ₽', 'Статус бота', 'Оплата (Москва)']
COST_HEADERS = ['Тираж, шт.', 'Печать конверта (0/1)', 'Печать яблока (0/1)',
                'Себестоимость · оценка, ₽']
COST_START = 23  # Y:AB, zero-based relative to column B
PROMO_START = 28  # AD:AH
PROMO_HEADERS = ['Промокод', 'Номинал промокода', 'Статус промокода',
                 'Скидка по промокоду, ₽', 'Скидка всего, ₽']
MOSCOW = ZoneInfo('Europe/Moscow')
LOG = logging.getLogger(__name__)


class SyncValidationError(ValueError):
    """Only fixed, non-sensitive diagnostic codes may be logged."""
    pass


def sheet_date(value):
    if value is None:
        return ''
    if isinstance(value, (int, float)):
        instant = datetime.fromtimestamp(value, timezone.utc)
    else:
        instant = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=timezone.utc)  # SQLite CURRENT_TIMESTAMP
    local = instant.astimezone(MOSCOW).replace(tzinfo=None)
    return (local - datetime(1899, 12, 30)).total_seconds() / 86400


def order_values(row):
    details = json.loads(row['details'])
    status = 'Оплачен' if row['paid_at'] is not None else 'В обработке'
    if row['cancelled']:
        status = {'expired':'Отменён · истёк резерв','customer':'Отменён · покупатель',
                  'unreserved':'Закрыт без резерва'}.get(row['cancel_reason'],'Отменён · менеджер')
    # Explicit accounting-only projection. Never transmit customer identity,
    # contact information, names, addresses, order files or tracklists.
    subtotal = details.get('subtotal', '')
    discount = details.get('discount_rub', '')
    return [str(row['id']), sheet_date(row['created_at']), subtotal,
            discount, details['total'], status, sheet_date(row['paid_at'])]


def validate_unit_costs(values):
    """Only numeric, finite, nonnegative model values are accepted."""
    if len(values) != 3 or any(type(v) not in (int, float)
                              or not math.isfinite(v) or v < 0 for v in values):
        raise SyncValidationError('invalid_unit_costs')
    if values[0] <= 0:
        raise SyncValidationError('nonpositive_base_cost')
    return values


def cost_values(row, unit_costs, previous):
    details = json.loads(row['details'])
    quantity = row['quantity']
    if type(quantity) is not int or quantity < 1:
        raise SyncValidationError('invalid_order_quantity')
    sleeve = int(bool(details.get('sleeve', False)))
    label = int(bool(details.get('label', False)))
    snapshot = previous[3]
    if snapshot == '':
        base, sleeve_extra, label_extra = unit_costs
        snapshot = round(quantity * (base + sleeve * sleeve_extra + label * label_extra), 2)
    elif type(snapshot) not in (int, float) or not math.isfinite(snapshot) or snapshot < 0:
        raise SyncValidationError('invalid_cost_snapshot')
    # Preserve the estimate captured when this order first reached the sheet.
    return [quantity, sleeve, label, snapshot]


def promo_values(row):
    """Use the immutable order snapshot, not current promo definitions."""
    details = json.loads(row['details'])
    code = str(details.get('promo_code') or '')
    total_discount = details.get('discount_rub', '')
    if not code:
        return ['', '', 'Без промокода', 0, total_discount]
    nominal = details.get('promo_percent')
    rate = nominal / 100 if type(nominal) in (int, float) else ''
    applied = details.get('promo_applied')
    source = details.get('discount_source')
    if applied is True or (applied is None and source == 'promo'):
        return [code, rate, 'Применён', total_discount, total_discount]
    if applied is False or source == 'quantity':
        return [code, rate, 'Не применён · скидка за тираж', 0, total_discount]
    # An old incomplete snapshot must not invent a historical discount.
    return [code, rate, 'Неизвестно', '', total_discount]


def plan_updates(orders, existing, unit_costs=None):
    """Reconcile by order ID; preserve manual fields and cost snapshots."""
    if unit_costs is not None:
        validate_unit_costs(unit_costs)
    occupied = {}
    reserved = set()
    for offset, cells in enumerate(existing):
        if cells and cells[0] != '':
            key = str(cells[0])
            if key in occupied:
                raise SyncValidationError('duplicate_sheet_order_ids')
            occupied[key] = FIRST_ROW + offset
        elif any(value != '' for value in cells[1:]):
            # Do not place an order into a blank-ID row with manual inputs.
            reserved.add(FIRST_ROW + offset)
    used = set(occupied.values()) | reserved
    free = iter(r for r in range(FIRST_ROW, LAST_ROW + 1) if r not in used)
    updates = []
    for order in orders:
        values = order_values(order)
        target = occupied.get(values[0])
        if target is None:
            target = next(free, None)
            if target is None:
                raise SyncValidationError('sheet_capacity_exceeded')
            occupied[values[0]] = target
        old = list(existing[target - FIRST_ROW]) if target - FIRST_ROW < len(existing) else []
        padded = old + [''] * 33
        if padded[:7] != values:
            updates.append({'range': f"'Заказы'!B{target}:H{target}", 'values': [values]})
        if unit_costs is not None:
            previous = padded[COST_START:COST_START+4]
            estimate = cost_values(order, unit_costs, previous)
            if estimate != previous:
                updates.append({'range': f"'Заказы'!Y{target}:AB{target}", 'values': [estimate]})
            promo = promo_values(order)
            if promo != padded[PROMO_START:PROMO_START+5]:
                updates.append({'range': f"'Заказы'!AD{target}:AH{target}", 'values': [promo]})
    return updates


def reconcile(orders, rows, costs, base):
    if not base or not rows or not rows[0] or rows[0][0] == '':
        return plan_updates(orders, rows, costs)
    if str(rows[0][0]) == '1' and abs(float(rows[0][1])-sheet_date(orders[0]['created_at'])) < .00001:
        return plan_updates(orders, rows, costs)
    n = max(i+1 for i,r in enumerate(rows) if r and r[0] != '')
    legacy = [(list(r)+['']*33)[:33] for r in rows[:n]]
    if (n <= base or n > base+len(orders)
            or any(str(r[0]) != str(i+1) for i,r in enumerate(legacy))
            or any(abs(float(r[1])-sheet_date(o['created_at'])) > .00001
                   for r,o in zip(legacy[base:],orders))
            or any(v != '' and not (i == 10 and v == 'Отменён')
                   for r in legacy[:base] for i,v in enumerate(r[:16]) if i >= 7)):
        raise SyncValidationError('unexpected_legacy_sheet')
    # Move real rows with their manual fields and cost snapshots. Leave formulas intact.
    shifted = legacy[base:] + [['']*33 for _ in range(base)]
    for r,o in zip(shifted[:n-base],orders):
        r[:7] = order_values(o)
        r[23:27] = cost_values(o,costs,r[23:27])
        r[28:33] = promo_values(o)
    updates = [{'range': f"'Заказы'!{a}8:{b}{7+n}", 'values': [r[i:j] for r in shifted]}
               for a,b,i,j in [('B','Q',0,16),('Y','AB',23,27),('AD','AH',28,33)]]
    return updates + plan_updates(orders, shifted+rows[n:], costs)


def hide_updates(rows, hidden):
    updates = []
    for i, row in enumerate(rows, FIRST_ROW):
        if len(row)<2 or str(row[0]) not in hidden:
            continue
        if not isinstance(row[1],(int,float)) or abs(row[1]-hidden[str(row[0])]) > .00001:
            continue
        for a,b,width in [('B','Q',16),('Y','AB',4),('AD','AH',5)]:
            updates.append({'range': f"'Заказы'!{a}{i}:{b}{i}", 'values': [['']*width]})
    return updates


def sync_once():
    # Lazy imports keep the bot usable without optional credentials.
    from google.oauth2.service_account import Credentials
    from google.auth.transport.requests import AuthorizedSession
    spreadsheet = os.environ['GOOGLE_SHEETS_ID'].strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]{20,}', spreadsheet):
        raise SyncValidationError('invalid_spreadsheet_id')
    try:
        info = json.loads(os.environ['GOOGLE_SERVICE_ACCOUNT_JSON'].strip())
    except (ValueError, TypeError):
        raise SyncValidationError('invalid_service_account_json') from None
    if (not isinstance(info, dict) or info.get('type') != 'service_account'
            or info.get('token_uri') != 'https://oauth2.googleapis.com/token'):
        raise SyncValidationError('invalid_service_account_type')
    try:
        credentials = Credentials.from_service_account_info(
            info, scopes=['https://www.googleapis.com/auth/spreadsheets'])
    except (ValueError, TypeError, KeyError):
        raise SyncValidationError('invalid_service_account_credentials') from None
    base = f'https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet}/values'
    with AuthorizedSession(credentials, refresh_timeout=20) as session:
        response = session.get(base + '/' + quote("'Заказы'!B7:AH1007", safe=''),
                               params={'valueRenderOption': 'UNFORMATTED_VALUE'}, timeout=25)
        response.raise_for_status()
        existing = response.json().get('values', [])
        if (not existing or existing[0][:7] != HEADERS
                or existing[0][COST_START:COST_START+4] != COST_HEADERS
                or existing[0][PROMO_START:PROMO_START+5] != PROMO_HEADERS):
            raise SyncValidationError('unexpected_sheet_headers')
        response = session.get(base + '/' + quote("'Себестоимость'!C26:C28", safe=''),
                               params={'valueRenderOption': 'UNFORMATTED_VALUE'}, timeout=25)
        response.raise_for_status()
        cost_rows = response.json().get('values', [])
        unit_costs = validate_unit_costs([r[0] for r in cost_rows if r])
        try:
            import finance
            finance.seed(unit_costs)
        except Exception as error:
            LOG.warning("Local cost setup pending (%s)", type(error).__name__)
        with closing(database.get_connection()) as db:
            import numbering
            series_offset = numbering.offset(db)
            db.execute("BEGIN")
            hidden = {str(r[0]-series_offset):sheet_date(r[1]) for r in db.execute(
                "SELECT id, created_at FROM shop_orders JOIN hidden_orders ON order_id=id")}
            orders = [dict(r,id=r['display_no']) for r in db.execute('SELECT * FROM live_orders ORDER BY id')]
        if hidden:
            updates = hide_updates(existing[1:], hidden) + plan_updates(orders, existing[1:], unit_costs)
        else:
            updates = reconcile(orders, existing[1:], unit_costs, series_offset)
        # RAW prevents promotion codes from becoming spreadsheet formulas.
        updates += [{'range': "'Настройки'!C12:C13", 'values': [
            ['Подключена'], [datetime.now(MOSCOW).strftime('%d.%m.%Y %H:%M:%S')]]}]
        response = session.post(base + ':batchUpdate', json={
            'valueInputOption': 'RAW', 'data': updates}, timeout=25)
        response.raise_for_status()


async def worker(app):
    if not (os.getenv('GOOGLE_SHEETS_ID') and os.getenv('GOOGLE_SERVICE_ACCOUNT_JSON')):
        yield
        return
    async def run():
        failures = 0
        while True:
            try:
                await asyncio.to_thread(sync_once)
                failures = 0
            except Exception as error:
                failures += 1
                # Do not log response bodies, credentials or customer details.
                reason = str(error) if isinstance(error, SyncValidationError) else type(error).__name__
                LOG.warning('Google Sheets sync pending; retrying (%s)', reason)
            await asyncio.sleep(min(30 * 2 ** min(failures, 4), 300))
    task = asyncio.create_task(run())
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
