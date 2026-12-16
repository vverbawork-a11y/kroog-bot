"""Public order sequence. Keep original IDs for Telegram links and file paths."""
import json
import time


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS order_series(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), test_through INTEGER, restored_at INTEGER)""")
    db.execute("CREATE TABLE IF NOT EXISTS hidden_orders(order_id INTEGER PRIMARY KEY, hidden_at INTEGER)")
    db.execute("DROP VIEW IF EXISTS live_orders")
    db.execute("""CREATE VIEW IF NOT EXISTS live_orders AS
        SELECT o.*,o.id-COALESCE((SELECT test_through FROM order_series),0) AS display_no
        FROM shop_orders o WHERE o.id NOT IN (SELECT order_id FROM hidden_orders) AND o.id>COALESCE((SELECT test_through FROM order_series),0)""")
    if offset(db):
        return
    # Match the confirmed sale and test batch, never the latest order dynamically.
    row = db.execute("""SELECT * FROM shop_orders WHERE id=12 AND created_at LIKE '2026-12-14 19:45:%'
        AND cancelled=1 AND cancel_reason='expired' AND paid_at IS NULL AND completed_at IS NULL
        AND user_id>0 AND quantity=1""").fetchone()
    if not row or db.execute("SELECT COUNT(*) FROM shop_orders WHERE id BETWEEN 1 AND 11").fetchone()[0]!=11:
        return
    info=json.loads(row["details"])
    if info.get("total")!=3000 or info.get("subtotal")!=6000:
        return
    now=int(time.time())
    db.execute("INSERT INTO order_series VALUES(1,11,?)",(now,))
    # Expiry returned the blank. Reserve it again once, including when stock
    # is already exhausted (never expose a negative inventory).
    db.execute("UPDATE colors SET stock=MAX(0,stock-?) WHERE id=?", (row["quantity"],row["color_id"]))
    db.execute("""UPDATE shop_orders SET cancelled=0,cancelled_at=NULL,cancel_reason=NULL,
        paid_at=?,expires_at=NULL,pickup=1,notified=1 WHERE id=12""",(now,))
    db.execute("DELETE FROM order_progress WHERE order_id=12 AND stage='cancelled'")
    db.execute("INSERT INTO order_progress(order_id,stage,changed,sent) VALUES(12,'ready',?,1)",(now,))
    db.execute("UPDATE promotion_uses SET released=1 WHERE order_id BETWEEN 1 AND 11")
    db.execute("UPDATE promotion_uses SET released=0 WHERE order_id=12")
    db.execute("""UPDATE promotions SET active=0 WHERE id IN
        (SELECT promo_id FROM reviews WHERE order_id<=11)""")


def offset(db):
    row=db.execute("SELECT test_through FROM order_series").fetchone()
    return row[0] if row else 0
