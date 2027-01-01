"""One release per order. All mutations run under the caller's BEGIN IMMEDIATE."""
import json
import time
from aiohttp import web
import calculator
import colours


def setup(db):
    db.execute("CREATE INDEX IF NOT EXISTS reserve_owner ON shop_orders(user_id,cancelled,paid_at)")
    db.execute("CREATE TABLE IF NOT EXISTS buyer_links (telegram INTEGER PRIMARY KEY, browser INTEGER UNIQUE NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS buyer_codes (digest TEXT PRIMARY KEY, telegram INTEGER UNIQUE NOT NULL, until_ts INTEGER NOT NULL)")


def policy(db, uid, qty):
    now = int(time.time())
    link = db.execute("SELECT telegram,browser FROM buyer_links WHERE telegram=? OR browser=?", (uid,uid)).fetchone()
    users = tuple(link) if link else (uid, uid)
    count, units = db.execute("""SELECT count(*),coalesce(sum(quantity),0) FROM live_orders
        WHERE coalesce(json_extract(details,'$.reserve_owner'),user_id) IN (?,?) AND cancelled=0 AND paid_at IS NULL
        AND coalesce(json_extract(details,'$.reserved'),1)=1""",users).fetchone()
    misses = db.execute("""SELECT count(*) FROM live_orders
        WHERE coalesce(json_extract(details,'$.reserve_owner'),user_id) IN (?,?) AND cancel_reason='expired' AND cancelled=1 AND paid_at IS NULL
        AND cancelled_at>? AND cancelled_at>coalesce((SELECT max(paid_at) FROM live_orders
        WHERE coalesce(json_extract(details,'$.reserve_owner'),user_id) IN (?,?) AND cancelled=0),0)""",(*users,now-30*86400,*users)).fetchone()[0]
    hours = 24 if qty <= 3 else 6
    if misses >= 2:
        hours = 3
    if qty+units > 10 or count >= 2 or misses >= 3:
        hours = 0
    return dict(reserved=bool(hours), reserve_hours=hours)


def composition(db, data, number):
    raw = data.get("items", [dict(color=data.get("color"),quantity=data.get("quantity"))])
    if not isinstance(raw,list) or not 1 <= len(raw) <= 128:
        raise web.HTTPBadRequest(text="Выберите цвета винила.")
    seen, lines = set(), []
    for entry in raw:
        if not isinstance(entry,dict):
            raise web.HTTPBadRequest(text="Проверьте состав тиража.")
        cid, qty = number(entry,"color",1), number(entry,"quantity",1)
        if cid in seen:
            raise web.HTTPBadRequest(text="Объедините одинаковые цвета.")
        seen.add(cid)
        row = db.execute("SELECT * FROM catalog_colors WHERE id=?", (cid,)).fetchone()
        if not row or row["stock"] < qty or row["name"] in {"Русалка","Фиолетовый дымчатый","Лиловый марбл"}:
            raise web.HTTPConflict(text="Остаток изменился. Обновите каталог и проверьте количество.")
        price = colours.record(row["name"],bool(row["is_black"]))["price"]
        part = calculator.calculate(row["is_black"], qty, data["sleeve"],data["label"],data["rush"],price)
        lines.append(dict(color=cid,name=row["name"],quantity=qty,unit_price=price,per_piece=part["per_piece"]))
    quantity = sum(x["quantity"] for x in lines)
    if "quantity" in data and number(data,"quantity",1) != quantity:
        raise web.HTTPBadRequest(text="Количество не совпадает с составом тиража.")
    if "color" in data and number(data,"color",1) != lines[0]["color"]:
        raise web.HTTPBadRequest(text="Проверьте первый цвет тиража.")
    subtotal = sum(x["per_piece"]*x["quantity"] for x in lines)
    percent = calculator.discount_percent(quantity)
    amount = round(subtotal*percent/100)
    name = lines[0]["name"] if len(lines)==1 else ", ".join(f'{x["name"]} × {x["quantity"]}' for x in lines)
    totals = dict(items=lines, quantity=quantity, urgent=data["rush"], subtotal=subtotal,
                  percent=percent, discount_rub=amount, total=subtotal-amount)
    if len(lines)==1:
        totals.update(unit_price=lines[0]["unit_price"],per_piece=lines[0]["per_piece"])
    return {"name":name,"id":lines[0]["color"]}, totals


def take(db, lines):
    for line in lines:
        n = line["quantity"]
        if not db.execute(
            "UPDATE colors SET stock=stock-? WHERE id=? AND stock>=? "
            "AND id IN (SELECT id FROM catalog_colors)", (n,line["color"],n)
        ).rowcount:
            raise web.HTTPConflict(text=f'Недостаточно заготовок «{line["name"]}». Оплата не отмечена. Остатки не изменены.')


def restore(db,row):
    details = json.loads(row["details"])
    if not details.get("reserved",True) and row["paid_at"] is None:
        return
    for line in details.get("items") or [{"quantity":row["quantity"],"color":row["color_id"]}]:
        if not db.execute("UPDATE colors SET stock=stock+? WHERE id=?", (line["quantity"],line["color"])).rowcount:
            raise web.HTTPConflict(text="Цвет отсутствует в базе. Возврат отменён.")


def close(db,row,reason,now):
    restore(db,row)
    db.execute("UPDATE shop_orders SET cancelled=1,cancel_reason=?,cancelled_at=? WHERE id=?",(reason,now,row["id"]))
    db.execute("UPDATE promotion_uses SET released=1 WHERE order_id=?", (row["id"],))


def receipt(row):
    details=json.loads(row["details"])
    return dict(id=row["id"],reserved=details.get("reserved",True),expires_at=row["expires_at"],
                cancelled=bool(row["cancelled"]),paid=bool(row["paid_at"]))


def install_holds(db):
    if "indefinite" in {r[1] for r in db.execute("PRAGMA table_info(shop_orders)")}:
        return
    db.execute("ALTER TABLE shop_orders ADD COLUMN indefinite INTEGER NOT NULL DEFAULT 0")
    # Owner-requested one-off for the existing public order, never a future #8.
    # Only extend a still active reservation. No stock movement or notification.
    now = int(time.time())
    db.execute("""UPDATE shop_orders SET indefinite=1,expires_at=NULL WHERE id IN (
        SELECT id FROM live_orders WHERE display_no=8 AND created_at <= '2026-12-29 11:36:52'
        AND expires_at>? AND cancelled=0 AND completed_at IS NULL AND paid_at IS NULL
        AND personal_erased_at IS NULL AND json_extract(details,'$.reserved')=1
        AND NOT EXISTS (SELECT 1 FROM rk_invoice i WHERE i.ref=live_orders.id AND i.state IN ('review','paid'))
        )""",(now,))


async def change_hold(request):
    import shop
    import robopay
    import database
    from contextlib import closing
    shop.admin(request)
    flag = (await shop.payload(request)).get("indefinite")
    if type(flag) is not bool:
        raise web.HTTPBadRequest(text="Укажи срок брони.")
    ref = int(request.match_info["id"])
    with closing(database.get_connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        now = int(time.time())
        shop.expire_orders(db,now)
        row = db.execute("""SELECT * FROM live_orders WHERE id=? AND cancelled=0 AND paid_at IS NULL
            AND completed_at IS NULL AND personal_erased_at IS NULL AND deferred_at IS NULL AND (expires_at>? OR indefinite=1)""",
            (ref,now)).fetchone()
        import yookassa_pay as yk
        yk.guard(db,ref)
        inv = robopay.invoice(db,ref)
        if not row or not json.loads(row["details"]).get("reserved",True) or (inv and inv["state"]!="open"):
            db.commit()
            raise web.HTTPConflict(text="Нужна действующая бронь неоплаченного заказа без спора по оплате.")
        if flag != bool(row["indefinite"]):
            hours = json.loads(row["details"]).get("reserve_hours") or 24
            deadline = None if flag else max(now+hours*3600,inv["deadline"] if inv else 0)
            db.execute("UPDATE shop_orders SET indefinite=?,expires_at=? WHERE id=?",(flag,deadline,ref))
    return web.json_response({"ok":True})
