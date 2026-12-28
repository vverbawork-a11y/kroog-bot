"""Resolve a manager's exact contact to a single, stable promo owner."""
import asyncio
from dataclasses import dataclass
import os
import re
import time

from aiohttp import web

import config
import verification
from promotions import PromoError


BOT = web.AppKey("promo_bot", object)
HANDLE_LIFETIME = 90 * 86400


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS promo_handles (
        user_id INTEGER PRIMARY KEY, handle_key TEXT NOT NULL, seen INTEGER NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS promo_handle_lookup ON promo_handles(handle_key)")


def handle_key(name):
    return verification.digest(config.BOT_TOKEN.encode(), "promo-handle:" + name.lower())


def remember(db, uid, username, seen):
    """Only call with authenticated Telegram data. Never index editable order fields."""
    if uid <= 0 or not config.BOT_TOKEN:
        return
    if not username or not re.fullmatch(r"[a-zA-Z0-9_]{1,32}", username):
        db.execute("DELETE FROM promo_handles WHERE user_id=? AND seen<=?", (uid,seen))
        return
    key = handle_key(username)
    db.execute("""INSERT INTO promo_handles VALUES(?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET handle_key=excluded.handle_key,seen=excluded.seen
                WHERE excluded.seen>promo_handles.seen OR
                      (excluded.seen=promo_handles.seen AND excluded.handle_key!=promo_handles.handle_key)""",
               (uid,key,seen))


@dataclass(frozen=True)
class Recipient:
    user_id: int
    label: str
    preview: str

    def public(self):
        # SQLite website IDs exceed JavaScript's safe integer range.
        return {"key": str(self.user_id), "label": self.preview, "telegram": self.user_id > 0}


def email_id(request, email):
    if "promo_email_key" in request:
        key = request["promo_email_key"](email)
    else:
        secret = os.getenv("KROOG_WEB_SECRET","").encode()
        if len(secret) < 32:
            raise PromoError("Выдача по почте пока недоступна.")
        key = verification.digest(secret, "email:"+email.lower())
    return verification.email_user_id(key)


def mask_mail(email):
    local, domain = email.split("@")
    return local[:2]+"…@"+domain


def phone_key(value):
    if not isinstance(value, str) or not re.fullmatch(r"\+?[0-9 ()-]{7,64}", value):
        return None
    digits = re.sub(r"\D", "", value)
    if len(digits)==11 and digits.startswith("8") and not value.startswith("+"):
        digits = "7"+digits[1:]
    if len(digits)==10 and digits.startswith("9") and not value.startswith("+"):
        digits = "7"+digits
    return digits if 7 <= len(digits) <= 15 else None


def by_phone(db, request, number):
    # Only the buyer's optional contact. A parcel may be addressed to somebody else.
    matches = {}
    for row in db.execute("""SELECT display_no,user_id,json_extract(details,'$.contact') AS contact,
            json_extract(details,'$.extra_contact') AS phone FROM live_orders
            WHERE personal_erased_at IS NULL AND cancelled=0 AND json_valid(details)
            AND json_type(details,'$.extra_contact')='text' ORDER BY id DESC"""):
        uid = row["user_id"]
        if phone_key(row["phone"]) != number or uid in matches:
            continue
        if not (uid > 0 or uid <= -(1<<61)):
            continue
        if matches:
            raise PromoError("У этого номера несколько профилей. Укажите @username или почту.")
        matches[uid] = row
    if not matches:
        raise PromoError("Номер не найден в контактах заказов. Укажите @username или почту.")
    uid, order = next(iter(matches.items()))
    contact = order["contact"] or ""
    if uid < 0:
        if contact.count("@") != 1 or email_id(request,contact) != uid:
            raise PromoError("Не удалось подтвердить профиль. Введите почту покупателя.")
        contact = mask_mail(contact)
    source = "Сайт" if uid < 0 else "Telegram"
    label = f"{source} · заказ №{order['display_no']}"
    return Recipient(uid, label, f"{label} · контакт {contact}. Сверьте получателя.")


async def by_handle(db, request, name):
    now = int(time.time())
    rows = db.execute("SELECT user_id,seen FROM promo_handles WHERE handle_key=? AND seen>=?",
                      (handle_key(name), now-HANDLE_LIFETIME)).fetchall()
    bot = request.app.get(BOT)
    if bot is None:
        # Standalone web process without a bot can only rely on a recent signed launch.
        matches = [r["user_id"] for r in rows if r["seen"] >= now-86400]
    else:
        # A legacy order is a hint for get_chat, never proof of handle ownership.
        candidates = {r["user_id"] for r in rows}
        if not candidates:
            candidates.update(r[0] for r in db.execute("""SELECT user_id FROM live_orders
                WHERE user_id>0 AND personal_erased_at IS NULL AND json_valid(details)
                AND json_extract(details,'$.contact')=? COLLATE NOCASE
                UNION SELECT user_id FROM shop_inquiries WHERE user_id>0 AND deleted_at IS NULL
                AND contact=? COLLATE NOCASE LIMIT 4""", ("@"+name,"@"+name)))
        matches = []
        if 0 < len(candidates) <= 3:
            async def current(uid):
                try:
                    async with asyncio.timeout(4):
                        chat = await bot.get_chat(chat_id=uid)
                    return chat.id == uid and (chat.username or "").lower() == name
                except Exception:
                    return False
            ids = sorted(candidates)
            results = await asyncio.gather(*(current(uid) for uid in ids))
            matches = [uid for uid,ok in zip(ids,results) if ok]
    if len(matches) != 1:
        raise PromoError("Не удалось подтвердить @username. Попросите покупателя открыть Mini App или укажите почту.")
    return Recipient(matches[0], "@"+name, "Telegram · @"+name)


async def resolve(db, request, value):
    if not isinstance(value,str) or not value.strip() or len(value)>254:
        raise PromoError("Проверьте получателя промокода.")
    value = value.strip()
    explicit = re.fullmatch(r"id[ :]+([1-9][0-9]{0,14})", value, re.I)
    # Plain Telegram IDs keep working. Recognize local phone numbers with 7/8
    # and eleven digits, or an explicitly formatted telephone number.
    numeric = re.fullmatch(r"[1-9][0-9]{0,9}", value)
    if explicit or numeric:
        uid = int(explicit[1] if explicit else value)
        return Recipient(uid, f"Telegram ID {uid}", f"Telegram ID {uid}")
    handle = re.fullmatch(r"(?:@|(?:https?://)?t\.me/)?([a-z][a-z0-9_]{3,31})/?",value,re.I|re.ASCII)
    if handle:
        return await by_handle(db,request,handle[1].lower())
    if "@" in value and not value.startswith("@"):
        from website import contact
        email = contact({"contact":value}).lower()
        return Recipient(email_id(request,email), mask_mail(email),
                         f"Сайт · {email}. Код появится после входа с этой почтой.")
    number = phone_key(value)
    if number:
        return by_phone(db,request,number)
    raise PromoError("Введите @username, телефон с кодом страны или электронную почту.")


async def notify(bot, promo):
    """Run once after the new private code has been committed."""
    if bot is None:
        return False
    message = (f"Ваш личный промокод в «Круге» — {promo['code']}.\n"
               f"Скидка {promo['percent']}% на один заказ. ")
    if promo["returning_only"]:
        message += "Действует со второго заказа. "
    if promo["expires_at"]:
        end = time.strftime("%d.%m.%Y в %H:%M",time.gmtime(promo["expires_at"]+3*3600))
        message += f"Срок действия истекает {end} МСК. "
    message += "\nПри оформлении применится самый выгодный промокод. Другой можно выбрать в разделе «У меня есть промокод»."
    try:
        async with asyncio.timeout(7):
            await bot.send_message(promo["user_id"], message, parse_mode=None)
    except Exception:
        return False
    return True
