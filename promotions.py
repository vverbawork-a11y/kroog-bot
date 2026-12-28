"""Server-authoritative, single-code discounts with transactional redemption."""
import hmac
import re
import time
import config
import account_links


class PromoError(ValueError):
    pass


def normalize(value):
    if not isinstance(value, str):
        raise PromoError("Введите один промокод.")
    code = value.strip().upper()
    if not re.fullmatch(r"[A-Z0-9_-]{3,32}", code):
        raise PromoError("Промокод: от 3 до 32 латинских букв, цифр, дефисов или подчёркиваний.")
    return code


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS promotions (
        id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE COLLATE NOCASE,
        percent INTEGER NOT NULL CHECK(percent BETWEEN 1 AND 100),
        max_uses INTEGER, expires_at INTEGER, user_id INTEGER,
        returning_only INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1,
        created_at INTEGER NOT NULL, deleted_at INTEGER)""")
    # Preserve existing promcodes and their usage history on old SQLite DBs.
    cols = {row[1] for row in db.execute("PRAGMA table_info(promotions)")}
    if "deleted_at" not in cols:
        db.execute("ALTER TABLE promotions ADD COLUMN deleted_at INTEGER")
    if "recipient_label" not in cols:
        db.execute("ALTER TABLE promotions ADD COLUMN recipient_label TEXT")
    if "recipient_claim" not in cols:
        db.execute("ALTER TABLE promotions ADD COLUMN recipient_claim TEXT")
    if "notice_pending" not in cols:
        db.execute("ALTER TABLE promotions ADD COLUMN notice_pending INTEGER NOT NULL DEFAULT 0")
    if "web_recipient" not in cols:
        db.execute("ALTER TABLE promotions ADD COLUMN web_recipient INTEGER")
    db.execute("""CREATE INDEX IF NOT EXISTS promo_claim ON promotions(recipient_claim)
                  WHERE recipient_claim IS NOT NULL""")
    db.execute("CREATE INDEX IF NOT EXISTS promo_notice ON promotions(id) WHERE notice_pending=1")
    db.execute("""CREATE TABLE IF NOT EXISTS promotion_uses (
        id INTEGER PRIMARY KEY, promo_id INTEGER NOT NULL, order_id INTEGER NOT NULL UNIQUE,
        user_id INTEGER NOT NULL, released INTEGER NOT NULL DEFAULT 0)""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS promo_user_active
        ON promotion_uses(promo_id,user_id) WHERE released=0""")


def create(db, data, now=None, *, recipient=None):
    now = int(time.time()) if now is None else now
    code = normalize(data.get("code"))
    percent = data.get("percent")
    if type(percent) is not int or not 1 <= percent <= 100:
        raise PromoError("Укажите скидку от 1 до 100%.")
    for name, label in (("max_uses", "Лимит использований"), ("user_id", "Telegram ID")):
        value = data.get(name)
        if value is not None and (type(value) is not int or not 1 <= value <= 10**15):
            raise PromoError(label + " должен быть положительным целым числом.")
    # Only the server-side resolver can supply a website account ID.
    user_id, label = data.get("user_id"), None
    if recipient is not None:
        if user_id is not None:
            raise PromoError("Укажите одного получателя.")
        user_id, label = recipient.user_id, recipient.label
    expires = data.get("expires_at")
    if expires is not None and (type(expires) is not int or not now < expires <= now + 10*366*86400):
        raise PromoError("Укажите будущую дату окончания, не более чем через 10 лет.")
    # Personal promotions must have a bounded purpose and lifetime.
    if user_id is not None and expires is None:
        expires = now + 90*86400
    returning = data.get("returning_only", False)
    if type(returning) is not bool:
        raise PromoError("Проверьте условие повторного заказа.")
    cursor = db.execute("""INSERT INTO promotions
        (code,percent,max_uses,expires_at,user_id,recipient_label,recipient_claim,returning_only,created_at)
        VALUES (?,?,?,?,?,?,?,?,?)""", (code, percent, data.get("max_uses"), expires,
                                        user_id, label, recipient.claim if recipient else None,
                                        int(returning), now))
    return cursor.lastrowid


def delete(db, promo_id, now=None):
    """Remove from the active catalogue; preserve past redemptions and orders.

    The old coupon identifier remains for the historical usage ledger. Move its
    name to a reserved, invalid format so the original code may be recreated.
    """
    row = db.execute(
        "SELECT id,code FROM promotions WHERE id=? AND deleted_at IS NULL",
        (promo_id,)
    ).fetchone()
    if row is None:
        return False
    now = int(time.time()) if now is None else now
    db.execute(
        "UPDATE promotions SET active=0, recipient_label=NULL, recipient_claim=NULL, web_recipient=NULL, notice_pending=0, deleted_at=?, code=? WHERE id=?",
        (now, "~deleted:" + str(promo_id) + ":" + row["code"], promo_id)
    )
    return True

def site_pass(row):
    """A private bearer pass for one promotion. It cannot log in or link profiles."""
    if not config.BOT_TOKEN or (row["user_id"] or 0)<=0 or row["web_recipient"] is not None:
        return None
    data=f"kroog:site-promo:v1:{row['id']}:{row['user_id']}:{row['created_at']}:{row['code']}"
    tag=hmac.digest(config.BOT_TOKEN.encode(),data.encode(),"sha256").hex()[:24].upper()
    return f"{row['id']}.{tag}"


def accept_site_pass(db, token, uid):
    # Caller holds BEGIN IMMEDIATE and verified the exact email session.
    error=PromoError("Ссылка недействительна или промокод уже добавлен. Проверьте раздел «Мои промокоды».")
    if (uid>-(1<<61) or not isinstance(token,str)
            or not re.fullmatch(r"[1-9][0-9]{0,17}\.[A-Fa-f0-9]{24}",token)):
        raise error
    row=db.execute("SELECT * FROM promotions WHERE id=?",(int(token.split(".")[0]),)).fetchone()
    if not row or not hmac.compare_digest(site_pass(row) or "",token.upper()):
        raise error
    paired=account_links.partner(db,row["user_id"])
    if paired is not None:
        if paired!=uid:
            raise PromoError("Этот промокод доступен по почте, привязанной к Telegram.")
        return validate(db,row["code"],uid)
    db.execute("UPDATE promotions SET web_recipient=? WHERE id=?",(uid,row["id"]))
    return validate(db,row["code"],uid)


def validate(db, value, user_id, now=None):
    code = normalize(value)
    now = int(time.time()) if now is None else now
    row = db.execute("SELECT * FROM promotions WHERE code=?", (code,)).fetchone()
    if not row or not row["active"] or row["deleted_at"] is not None:
        raise PromoError("Промокод не найден или отключён.")
    if row["expires_at"] is not None and row["expires_at"] <= now:
        raise PromoError("Срок действия промокода истёк.")
    other=account_links.partner(db,user_id)
    allowed=(row["user_id"] is None or row["user_id"]==user_id or
             row["web_recipient"]==user_id or
             (row["user_id"]==other and row["web_recipient"] is None))
    if row["recipient_claim"] is not None or not allowed:
        raise PromoError("Этот промокод предназначен другому получателю.")
    if row["returning_only"] and not db.execute(
            "SELECT 1 FROM live_orders WHERE user_id IN (?,?,?,?) AND cancelled=0 LIMIT 1",
            (user_id,other,row["user_id"],row["web_recipient"])).fetchone():
        raise PromoError("Этот промокод доступен после первого оформленного заказа.")
    if db.execute("SELECT 1 FROM promotion_uses WHERE promo_id=? AND user_id IN (?,?) AND released=0",
                  (row["id"], user_id,other)).fetchone():
        raise PromoError("Вы уже использовали этот промокод.")
    count = db.execute("SELECT COUNT(*) FROM promotion_uses WHERE promo_id=? AND released=0",
                       (row["id"],)).fetchone()[0]
    if row["user_id"] is not None and count:
        raise PromoError("Вы уже использовали этот промокод.")
    if row["max_uses"] is not None and count >= row["max_uses"]:
        raise PromoError("Лимит использований промокода исчерпан.")
    return dict(row)


def discount(totals, promo):
    """Use the greater discount; do not stack codes or quantity discounts."""
    volume = totals["percent"]
    applied = promo["percent"] > volume
    percent = max(volume, promo["percent"])
    amount = round(totals["subtotal"] * percent / 100)
    return dict(totals, volume_percent=volume, percent=percent, discount_rub=amount,
                total=totals["subtotal"]-amount, promo_code=promo["code"],
                promo_percent=promo["percent"], promo_applied=applied,
                discount_source="promo" if applied else "quantity")
