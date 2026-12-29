"""Owner's on-demand delivery funding panel. Read-only carrier calls, amounts in kopecks."""
import asyncio
import base64
import hmac
import json
import logging
import os
import re
import tempfile
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import aiohttp
from aiohttp import web
from cryptography.fernet import Fernet

import config
import database
import finance
import postal_checkout
import ozon_delivery

SELLER_URL = "https://api-seller.ozon.ru/v1/finance/balance"
POST_URL = "/1.0/counterpart/balance"
LOG = logging.getLogger(__name__)


@dataclass
class Need:
    count: int = 0
    cost: int = 0
    pending: int = 0
    pending_cost: int = 0
    unknown: int = 0


@dataclass(frozen=True)
class Reading:
    amount: int | None
    source: str
    advisory: bool = False


def needs(db):
    """Only unfulfilled paid or explicitly deferred orders. Never read a customer address, attachment or token."""
    result = {"postal": Need(), "ozon": Need(), "cdek": Need()}
    rows = db.execute("""SELECT o.details, f.freight, f.refund, s.packages, s.cutoff, s.order_number,
        s.idem LIKE 'post-%' AS mail
        FROM live_orders o LEFT JOIN oz_shipping s ON s.ref=o.id
        LEFT JOIN finance_orders f ON f.ref=o.id
        WHERE (o.paid_at IS NOT NULL OR o.deferred_at IS NOT NULL) AND o.cancelled=0 AND o.pickup=0
          AND o.completed_at IS NULL AND o.personal_erased_at IS NULL
          AND NOT EXISTS (SELECT 1 FROM order_progress p WHERE p.order_id=o.id AND p.stage='sent')""")
    for row in rows:
        details = json.loads(row["details"])
        carrier = details.get("carrier") or ("ozon" if details.get("oz_fee") else "cdek")
        if row["mail"] is not None:
            carrier = "postal" if row["mail"] else "ozon"
        if carrier not in result:
            continue
        if row["refund"] and row["refund"] >= finance.cents(details["total"]):
            continue
        n = result[carrier]
        # Use an accepted re-quote in preference to the original, insured checkout price.
        cost = row["freight"] or finance.delivery_fee(details)
        packages = json.loads(row["packages"] or "[]")
        states = {p.get("status") for p in packages}
        if states and states <= {"canceled", "cancelled", "delivered", "returned", "on_way", "in_transit"}:
            continue
        if type(cost) is not int or cost <= 0:
            n.unknown += 1
            continue
        # An approval can predate settlement. Do not recommend funding a second time
        # for a batch that might have already been charged, including a mixed batch.
        if (row["order_number"] or row["cutoff"] or packages) and not (
                carrier == "ozon" and states and states <= {"created", "forming_failed"}):
            n.pending += 1
            n.pending_cost += cost
        else:
            n.count += 1
            n.cost += cost
    return result


def seller_path():
    return Path(database.DB_PATH).resolve().with_name(".kroog-ozon-finance.enc")


def vault():
    secret = os.environ.get("KROOG_WEB_SECRET", "").encode()
    if len(secret) < 32:
        raise web.HTTPServiceUnavailable()
    return Fernet(base64.urlsafe_b64encode(hmac.digest(secret, b"kroog/ozon/finance/v1", "sha256")))


def save_seller(data):
    target = seller_path()
    encrypted = vault().encrypt(json.dumps(data).encode())
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
        try:
            f.write(encrypted)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, target)
        finally:
            Path(f.name).unlink(missing_ok=True)


def postal_reading(data, today):
    enabled = data.get("work-with-balance")
    if enabled not in (None, True, 1):
        return Reading(None, "По договору не включён онлайн-баланс.")
    value = data["balance"]
    if type(value) is not int or abs(value) > 10**13:
        raise ValueError()
    stamp = data.get("balance-date")
    if stamp:
        day = date.fromisoformat(stamp)
        if day != today:
            return Reading(None, f"Последние данные за {day:%d.%m.%Y} · {rub(value)}. Нужна сверка.")
    return Reading(value, "По договору")


async def postal(today):
    if not postal_checkout.connected():
        return Reading(None, "Подключи Почту в настройках склада.")
    data = await postal_checkout.call("GET", POST_URL)
    return postal_reading(data, today)


def closing_amount(data):
    # This is the seller ledger, NOT proof of spendable funds on a delivery account.
    obj = data["total"]["closing_balance"]
    raw = obj["value"]
    if obj["currency_code"] != "RUB" or not re.fullmatch(r"-?[0-9]{1,11}(?:\.[0-9]{1,2})?", str(raw)):
        raise ValueError()
    return int(Decimal(str(raw))*100)


async def seller_account(keys, today):
    # Seller API is separate from Delivery OAuth. Never send a delivery secret here.
    headers = {"Client-Id": keys["seller_id"], "Api-Key": keys["seller_key"]}
    period = {"date_from": (today-timedelta(days=6)).isoformat(), "date_to": today.isoformat()}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
        async with session.post(SELLER_URL, headers=headers, json=period, allow_redirects=False) as response:
            if response.status in (401, 403):
                raise PermissionError()
            if response.status != 200:
                raise ValueError()
            data = await response.json(content_type=None, loads=lambda x: json.loads(x, parse_float=Decimal))
    return Reading(closing_amount(data), "Отчёт Seller", advisory=True)


async def ozon(today):
    if not seller_path().is_file():
        return Reading(None, "Отчёт Seller не подключён. Сверь доступный остаток в Ozon Доставке.")
    keys = json.loads(vault().decrypt(seller_path().read_bytes()))
    if not ozon_delivery.path().is_file() or keys["delivery_id"] != ozon_delivery.read()["client_id"]:
        return Reading(None, "Проверь связь с кабинетом Ozon Доставки.")
    return await seller_account(keys, today)


async def fetch(reader, today):
    try:
        async with asyncio.timeout(14):
            return await reader(today)
    except PermissionError:
        return Reading(None, "Нет доступа к финансовому отчёту.")
    except Exception as exc:
        # Never relay upstream response bodies, credentials or customer data.
        LOG.warning("Delivery balance unavailable (%s, %s)", getattr(reader, "__name__", "provider"), type(exc).__name__)
        return Reading(None, "Баланс не получен. Проверь кабинет или обнови данные.")


def rub(amount):
    major, minor = divmod(abs(amount), 100)
    return ("−" if amount < 0 else "") + f"{major:,}".replace(",", " ") + (f",{minor:02}" if minor else "") + " ₽"


def block(name, demand, reading):
    lines = [name]
    warning = False
    if reading is None:
        lines.append("Оплата по счёту за месяц.")
    elif reading.amount is None:
        lines.append(reading.source)
    else:
        lines.append(f"{reading.source} · {rub(reading.amount)}")
    if demand.count:
        lines.append(f"К отправке · {demand.count} зак. на {rub(demand.cost)}")
    elif not demand.unknown and not demand.pending:
        lines.append("Нет заказов к отправке.")
    if demand.unknown:
        lines.append(f"Без тарифа · {demand.unknown} зак. Проверь стоимость.")
    if reading is not None and (demand.count or demand.unknown):
        if reading.amount is None or demand.unknown:
            lines.append("Сумму пополнения нужно сверить.")
            warning = True
        else:
            gap = max(0, demand.cost - reading.amount)
            warning = gap > 0 or reading.advisory
            if reading.advisory:
                lines.append(f"Разница по отчёту · {rub(gap)}")
                lines.append("Сверь доступный остаток в Ozon Доставке перед переводом.")
            else:
                lines.append(f"Пополнить · {rub(gap)}" if gap else "Пополнять не нужно")
    if demand.pending:
        lines.append(f"Отдельно в оформлении · {demand.pending} зак. на {rub(demand.pending_cost)}. Проверь списания.")
    return "\n".join(lines), warning or bool(demand.pending)


async def report(now):
    post, seller = await asyncio.gather(fetch(postal, now.date()), fetch(ozon, now.date()))
    with closing(database.get_connection()) as db:
        orders = needs(db)
    parts = []
    notices = []
    for key, name, reading in (("postal", "Почта России", post), ("ozon", "Ozon Доставка", seller),
                               ("cdek", "СДЭК", None)):
        demand = orders[key]
        body, alert = block(name, demand, reading)
        parts.append(body)
        if alert:
            deficit = (reading.amount is not None and not reading.advisory and demand.count
                       and not demand.unknown and demand.cost > reading.amount)
            action = "пополнить на "+rub(demand.cost-reading.amount) if deficit else "сверить"
            if deficit and demand.pending:
                action += " и сверить списания"
            notices.append(f"{name} · {action}")
    parts.append(f"Оплаченные заказы · {now:%d.%m, %H:%M} МСК. Учти переводы в пути.")
    return {"text": "\n\n".join(parts), "notice": " · ".join(notices), "saved": seller_path().is_file()}


async def manage(request):
    import shop
    shop.admin(request)
    shop.limit_requests(config.ADMIN_ID, "delivery-balances", 10)
    data = await shop.payload(request)
    op = data.get("op")
    if op == "status":
        return web.json_response(await report(datetime.now(finance.MSK)))
    if op == "disconnect":
        seller_path().unlink(missing_ok=True)
        return web.json_response({"saved": False})
    if op != "connect" or data.get("confirmed") is not True:
        raise web.HTTPBadRequest(text="Подтверди, что это тот же кабинет Ozon.")
    cid, key = data.get("seller_id"), data.get("seller_key")
    if not (isinstance(cid, str) and re.fullmatch(r"[1-9][0-9]{0,21}", cid)
            and isinstance(key, str) and re.fullmatch(r"[!-~]{8,512}", key)):
        raise web.HTTPBadRequest(text="Проверь Client-Id и ключ Seller API.")
    if not ozon_delivery.path().is_file():
        raise web.HTTPConflict(text="Сначала подключи Ozon Доставку.")
    delivery = ozon_delivery.read()
    if key == delivery.get("client_secret"):
        raise web.HTTPBadRequest(text="Нужен отдельный ключ Seller API.")
    keys = dict(seller_id=cid, seller_key=key, delivery_id=delivery["client_id"])
    try:
        await seller_account(keys, datetime.now(finance.MSK).date())
    except Exception:
        raise web.HTTPConflict(text="Нет подтверждённого отчёта Seller в рублях. Проверь доступ к финансам.") from None
    if ozon_delivery.read()["client_id"] != keys["delivery_id"]:
        raise web.HTTPConflict(text="Изменился кабинет Ozon. Попробуй снова.")
    save_seller(keys)
    return web.json_response({"saved": True})
