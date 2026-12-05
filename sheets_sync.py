"""Optional one-way, retryable order mirror. Google never controls bot state.

Only B:H belong to this worker; I:Q are manager inputs and R:X are formulas.
One worker per bot/database. IDs, not row offsets, identify existing orders.
"""
import asyncio
import json
import logging
import os
import re
from contextlib import closing, suppress
from datetime import datetime, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

import database

FIRST_ROW = 8
LAST_ROW = 1007
HEADERS = ['№ заказа', 'Создан (Москва)', 'Telegram ID', 'Контакт',
           'Товар, ₽', 'Статус бота', 'Оплата (Москва)']
MOSCOW = ZoneInfo('Europe/Moscow')
LOG = logging.getLogger(__name__)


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
        status = 'Отменён · 24 часа' if row['cancel_reason'] == 'expired' else 'Отменён · менеджер'
    return [str(row['id']), sheet_date(row['created_at']), str(row['user_id']),
            str(details.get('contact', '')), details['total'], status, sheet_date(row['paid_at'])]


def plan_updates(orders, existing):
    """Pure reconciliation; fail closed on duplicates or template overflow."""
    occupied = {}
    for offset, cells in enumerate(existing):
        if cells and cells[0] != '':
            key = str(cells[0])
            if key in occupied:
                raise ValueError('Duplicate order IDs in sheet')
            occupied[key] = FIRST_ROW + offset
    used = set(occupied.values())
    free = iter(r for r in range(FIRST_ROW, LAST_ROW + 1) if r not in used)
    updates = []
    for order in orders:
        values = order_values(order)
        target = occupied.get(values[0])
        if target is None:
            target = next(free, None)
            if target is None:
                raise ValueError('Order sheet capacity exceeded')
            occupied[values[0]] = target
        old = existing[target - FIRST_ROW] if target - FIRST_ROW < len(existing) else []
        if (old + [''] * 7)[:7] != values:
            updates.append({'range': f"'Заказы'!B{target}:H{target}", 'values': [values]})
    return updates


def sync_once():
    # Lazy imports keep the bot usable without optional credentials.
    from google.oauth2.service_account import Credentials
    from google.auth.transport.requests import AuthorizedSession
    spreadsheet = os.environ['GOOGLE_SHEETS_ID']
    if not re.fullmatch(r'[A-Za-z0-9_-]{20,}', spreadsheet):
        raise ValueError('Invalid spreadsheet ID')
    info = json.loads(os.environ['GOOGLE_SERVICE_ACCOUNT_JSON'])
    if (info.get('type') != 'service_account'
            or info.get('token_uri') != 'https://oauth2.googleapis.com/token'):
        raise ValueError('Expected a Google service-account key')
    credentials = Credentials.from_service_account_info(
        info, scopes=['https://www.googleapis.com/auth/spreadsheets'])
    base = f'https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet}/values'
    with AuthorizedSession(credentials, refresh_timeout=20) as session:
        response = session.get(base + '/' + quote("'Заказы'!B7:H1007", safe=''),
                               params={'valueRenderOption': 'UNFORMATTED_VALUE'}, timeout=25)
        response.raise_for_status()
        existing = response.json().get('values', [])
        if not existing or existing[0] != HEADERS:
            raise ValueError('Unexpected sheet headers')
        with closing(database.get_connection()) as db:
            orders = db.execute('SELECT * FROM shop_orders ORDER BY id').fetchall()
        updates = plan_updates(orders, existing[1:])
        # RAW prevents customer text from becoming spreadsheet formulas.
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
                LOG.warning('Google Sheets sync pending; retrying (%s)', type(error).__name__)
            await asyncio.sleep(min(30 * 2 ** min(failures, 4), 300))
    task = asyncio.create_task(run())
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
