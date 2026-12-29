"""Stable application codes and a separate sequence for paid, finished orders."""
import json
import time


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS order_series(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), test_through INTEGER, restored_at INTEGER)""")
    db.execute("CREATE TABLE IF NOT EXISTS hidden_orders(order_id INTEGER PRIMARY KEY, hidden_at INTEGER)")
    if "completed_no" not in {r[1] for r in db.execute("PRAGMA table_info(shop_orders)")}:
        db.execute("ALTER TABLE shop_orders ADD COLUMN completed_no INTEGER")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS completed_series ON shop_orders(completed_no) WHERE completed_no IS NOT NULL")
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


def code(ref):
    """Permanent alphabetic reference. Compatible with the offline label preview."""
    n = int(ref)
    result = ""
    while n or len(result)<4:
        n, letter = divmod(n,26)
        result = chr(65+letter)+result
    return "K-"+result


def production_counts(db):
    # Count orders, never copies. No side effects on completion, stock or billing.
    return db.execute("""SELECT count(*) FROM live_orders o WHERE cancelled=0 AND
        (o.completed_at IS NOT NULL OR o.made=1 OR EXISTS (
         SELECT 1 FROM order_progress p WHERE p.order_id=o.id AND p.stage IN ('ready','sent')))""").fetchone()[0]


def install_production(db):
    if "made" in {r[1] for r in db.execute("PRAGMA table_info(shop_orders)")}:
        return
    db.execute("ALTER TABLE shop_orders ADD COLUMN made INTEGER NOT NULL DEFAULT 0")
    # Owner confirmed production of the existing held order. This internal
    # annotation does not announce readiness to the buyer or change payment.
    db.execute("""UPDATE shop_orders SET made=1 WHERE id IN (
        SELECT id FROM live_orders WHERE display_no=8 AND created_at<='2026-12-29 11:36:52'
        AND cancelled=0 AND indefinite=1 AND paid_at IS NULL AND personal_erased_at IS NULL)""")


def assign_completed(db):
    # Called under the same write transaction as completion or the startup migration.
    # Keep issued numbers stable, even if a past order is later hidden from the UI.
    db.execute("""WITH missing AS MATERIALIZED (
        SELECT id, (SELECT coalesce(max(completed_no),0) FROM shop_orders) +
               row_number() OVER (ORDER BY completed_at,id) AS serial
        FROM live_orders WHERE completed_no IS NULL AND completed_at IS NOT NULL
        AND paid_at IS NOT NULL AND cancelled=0)
        UPDATE shop_orders SET completed_no=(SELECT serial FROM missing WHERE missing.id=shop_orders.id)
        WHERE id IN (SELECT id FROM missing)""")


def label(row):
    return "№"+str(row["completed_no"]) if row["completed_no"] else code(row["id"])
