"""One Telegram identity and one exact verified site profile can share their private workspace.
A reservation key, editable contact, or single coupon link never proves identity.
"""
from contextlib import closing
import hashlib
import re
import secrets
import time

from aiohttp import web
import database

LIFETIME = 600
TOKEN = re.compile(r"[A-Za-z0-9_-]{32}")


def setup(db):
    # Old pairs identified a *group* of email aliases just for stock limits.
    # Require proof again before sharing private codes with a particular login.
    if "profile_id" not in {r[1] for r in db.execute("PRAGMA table_info(buyer_links)")}:
        db.execute("ALTER TABLE buyer_links ADD COLUMN profile_id INTEGER")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS linked_profile ON buyer_links(profile_id)")
    db.execute("""CREATE TABLE IF NOT EXISTS telegram_link_requests (
        ticket TEXT PRIMARY KEY, session INTEGER UNIQUE NOT NULL, profile_id INTEGER NOT NULL,
        expires INTEGER NOT NULL, telegram INTEGER, handle TEXT)""")


    # Existing links explicitly promised separate order histories. Never silently upgrade them.
    for table in ("buyer_links","buyer_codes","telegram_link_requests"):
        if "sharing" not in {r[1] for r in db.execute(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN sharing INTEGER NOT NULL DEFAULT 0")


def shared(db, uid):
    row=db.execute("""SELECT telegram,profile_id FROM buyer_links WHERE sharing=1
                   AND profile_id IS NOT NULL AND (telegram=? OR profile_id=?)""",(uid,uid)).fetchone()
    return (row[1] if uid>0 else row[0]) if row else None


def partner(db, uid):
    row = db.execute("SELECT profile_id FROM buyer_links WHERE telegram=?", (uid,)).fetchone() if uid>0 else (
        db.execute("SELECT telegram FROM buyer_links WHERE profile_id=?", (uid,)).fetchone())
    return row[0] if row else None


def bind(db, telegram, profile, owner, *, sharing=False):
    """Call only within a write transaction with proof from both sides."""
    if telegram<=0 or profile>-(1<<61) or owner>-(1<<61):
        raise web.HTTPForbidden()
    rows = db.execute("SELECT * FROM buyer_links WHERE telegram=? OR browser=? OR profile_id=?",
                      (telegram, owner, profile)).fetchall()
    if rows:
        row=rows[0]
        if (len(rows)!=1 or row["telegram"]!=telegram or row["browser"]!=owner
                or row["profile_id"] not in (None, profile)):
            raise web.HTTPConflict(text="Этот Telegram или почта уже связаны с другим профилем. Проверьте аккаунт.")
        db.execute("UPDATE buyer_links SET profile_id=? WHERE telegram=?", (profile, telegram))
    else:
        db.execute("INSERT INTO buyer_links(telegram,browser,profile_id) VALUES(?,?,?)",
                   (telegram,owner,profile))
    if sharing:
        db.execute("UPDATE buyer_links SET sharing=1 WHERE telegram=?",(telegram,))
    db.execute("DELETE FROM buyer_codes WHERE telegram=?", (telegram,))
    db.execute("DELETE FROM telegram_link_requests WHERE profile_id=? OR telegram=?", (profile,telegram))


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def number(token):
    return f"{int(digest(token)[:8],16)%10000:04d}"


def waiting(db, token):
    return bool(TOKEN.fullmatch(token) and db.execute("""SELECT 1 FROM telegram_link_requests
                WHERE ticket=? AND expires>? AND telegram IS NULL""", (digest(token),int(time.time()))).fetchone())


def approve(db, token, telegram, username):
    """Only invoked by the private bot callback. Website must still confirm."""
    if telegram<=0 or not TOKEN.fullmatch(token):
        return False
    handle=username if re.fullmatch(r"[a-zA-Z0-9_]{1,32}",username or "") else None
    return bool(db.execute("""UPDATE telegram_link_requests SET telegram=?,handle=?
               WHERE ticket=? AND expires>? AND telegram IS NULL""",
               (telegram,handle,digest(token),int(time.time()))).rowcount)


async def website_link(request):
    import shop
    import profiles
    if "limit_owner" not in request or "web_session" not in request:
        raise web.HTTPForbidden(text="Для привязки подтвердите почту на сайте.")
    profile, session = request["web_guest"], request["web_session"]
    data = await shop.payload(request) if request.method=="POST" else {}
    action = data.get("action") if request.method=="POST" else "status"
    if action not in ("begin","status","confirm","cancel"):
        raise web.HTTPBadRequest(text="Неизвестное действие.")
    if action=="begin":
        shop.limit_requests(profile,"telegram-link",10,600)
    now=int(time.time())
    with closing(database.get_connection()) as db,db:
        if action!="status":
            db.execute("BEGIN IMMEDIATE")
        if action=="begin":
            if shared(db,profile) or (partner(db,profile) and data.get("sharing") is not True):
                return web.json_response({"linked":True,"shared":bool(shared(db,profile)),"codes":profiles.active_codes(db,profile)})
            token=secrets.token_urlsafe(24)
            db.execute("DELETE FROM telegram_link_requests WHERE session=? OR expires<=?",(session,now))
            db.execute("INSERT INTO telegram_link_requests(ticket,session,profile_id,expires,sharing) VALUES(?,?,?,?,?)",
                       (digest(token),session,profile,now+LIFETIME,int(data.get("sharing") is True)))
            return web.json_response({"token":token,"number":number(token),"lifetime":LIFETIME})
        token=request.headers.get("X-Kroog-Link","")
        if not TOKEN.fullmatch(token):
            raise web.HTTPBadRequest(text="Проверьте ссылку.")
        row=db.execute("""SELECT * FROM telegram_link_requests WHERE ticket=? AND session=?
                       AND profile_id=? AND expires>?""",(digest(token),session,profile,now)).fetchone()
        if action=="status" and shared(db,profile):
            return web.json_response({"linked":True,"shared":True,"codes":profiles.active_codes(db,profile)})
        if not row:
            raise web.HTTPGone(text="Запрос истёк или отменён. Начните привязку заново.")
        if action=="cancel":
            db.execute("DELETE FROM telegram_link_requests WHERE ticket=?",(row["ticket"],))
            return web.json_response({"cancelled":True})
        if action=="status":
            if not row["telegram"]:
                return web.json_response({"approved":False})
            label="@"+row["handle"] if row["handle"] else "Telegram · ID …"+str(row["telegram"])[-4:]
            return web.json_response({"approved":True,"label":label})
        if not row["telegram"]:
            raise web.HTTPConflict(text="Сначала подтвердите привязку в Telegram.")
        bind(db,row["telegram"],profile,request["limit_owner"],sharing=row["sharing"])
        return web.json_response({"linked":True,"shared":bool(shared(db,profile)),"codes":profiles.active_codes(db,profile)})
