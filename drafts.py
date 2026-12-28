"""Private, versioned studio projects. Files never enter the order upload area."""
import hashlib
import hmac
import json
import re
import shutil
import time
from contextlib import closing
from pathlib import Path

from aiohttp import web
import account_links
import artwork
import config
import database

LIFETIME = 30 * 86400
FILE_LIMIT = 6 * artwork.GIB
KEY = re.compile("[0-9a-f]{32}")


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS studio_drafts (
        id TEXT PRIMARY KEY, owner INTEGER NOT NULL, revision INTEGER NOT NULL,
        modified INTEGER NOT NULL, project TEXT NOT NULL, manual INTEGER NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS studio_owner ON studio_drafts(owner,modified)")
    db.execute("""CREATE TABLE IF NOT EXISTS studio_files (
        id TEXT PRIMARY KEY, owner INTEGER NOT NULL, size INTEGER NOT NULL, total INTEGER NOT NULL,
        touched INTEGER NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS studio_files_owner ON studio_files(owner)")
    db.execute("""CREATE TABLE IF NOT EXISTS studio_refs (
        draft TEXT NOT NULL, file TEXT NOT NULL, PRIMARY KEY(draft,file))""")
    db.execute("CREATE INDEX IF NOT EXISTS studio_file_refs ON studio_refs(file)")


def root():
    folder=Path(database.DB_PATH).resolve().parent / "studio-drafts"
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    return folder


def cleanup(db,now):
    db.execute("DELETE FROM studio_drafts WHERE modified<=?",(now-LIFETIME,))
    db.execute("DELETE FROM studio_refs WHERE draft NOT IN (SELECT id FROM studio_drafts)")
    for row in db.execute("""SELECT id FROM studio_files WHERE touched<=?
            AND NOT EXISTS (SELECT 1 FROM studio_refs WHERE file=studio_files.id)""",(now-86400,)).fetchall():
        (root()/row[0]).unlink(missing_ok=True)
        db.execute("DELETE FROM studio_files WHERE id=?",(row[0],))


def space(request,uid):
    if uid<=0 and "limit_owner" not in request:
        return None
    return hmac.digest(config.BOT_TOKEN.encode(),f"draft-space:{uid}".encode(),"sha256").hex()[:32]


def identity(request):
    import shop
    uid=shop.identity(request)["id"]
    key=space(request,uid)
    if not key or request.headers.get("X-Draft-Space")!=key:
        raise web.HTTPForbidden(text="Для черновиков войдите в свой профиль заново.")
    return uid


def key(value):
    if not isinstance(value,str) or not KEY.fullmatch(value):
        raise web.HTTPBadRequest(text="Неверный номер черновика.")
    return value


def authorised(db,uid,ref):
    row=db.execute("""SELECT * FROM studio_drafts WHERE id=? AND owner IN (?,?) AND modified>?""",
                   (ref,uid,account_links.shared(db,uid),int(time.time())-LIFETIME)).fetchone()
    if not row:
        raise web.HTTPNotFound(text="Черновик недоступен или удалён.")
    return row


async def get(request):
    uid=identity(request)
    ref=request.match_info.get("draft")
    with closing(database.get_connection()) as db:
        if not ref:
            result=[]
            for row in db.execute("""SELECT * FROM studio_drafts WHERE owner IN (?,?) AND modified>?
                    ORDER BY modified DESC,rowid DESC""",(uid,account_links.shared(db,uid),int(time.time())-LIFETIME)):
                data=json.loads(row["project"])
                result.append(dict(id=row["id"],revision=row["revision"],date=row["modified"],idx=data["idx"],
                                   manual=bool(row["manual"]),telegram=row["owner"]>0,
                                   tracks=sum(map(len,data["queues"])),items=data["items"]))
            return web.json_response({"drafts":result})
        row=authorised(db,uid,key(ref))
        file=request.match_info.get("file")
        if not file:
            return web.json_response(dict(id=ref,revision=row["revision"],manual=bool(row["manual"]),
                                          project=json.loads(row["project"])))
        if not db.execute("SELECT 1 FROM studio_refs WHERE draft=? AND file=?",(ref,key(file))).fetchone():
            raise web.HTTPNotFound()
        return web.FileResponse(root()/file,headers={"Content-Disposition":"attachment",
            "Content-Type":"application/octet-stream","Content-Security-Policy":"default-src 'none'; sandbox"})


async def chunk(request):
    import shop
    uid=identity(request)
    ref=key(request.headers.get("X-File-Id"))
    body=await request.read()
    def number(field):
        raw=request.headers.get(field,"")
        if not re.fullmatch("[0-9]{1,10}",raw):
            raise web.HTTPBadRequest()
        return int(raw)
    offset,total=number("X-File-Offset"),number("X-File-Size")
    end=offset+len(body)
    if not body or len(body)>artwork.MAX_CHUNK or end>total or total>artwork.MAX_AUDIO:
        raise web.HTTPBadRequest(text="Проверьте размер файла.")
    if not offset:
        shop.limit_requests(uid,"draft-files",240,3600)
    now=int(time.time())
    with closing(database.get_connection()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT * FROM studio_files WHERE id=?",(ref,)).fetchone()
        path=root()/ref
        if row:
            if row["owner"]!=uid or row["total"]!=total or not path.is_file():
                raise web.HTTPConflict(text="Не удалось продолжить загрузку файла.")
            if offset<row["size"] and end<=row["size"]:
                with path.open("rb") as src:
                    src.seek(offset)
                    if src.read(len(body))==body:
                        db.execute("UPDATE studio_files SET touched=? WHERE id=?",(now,ref))
                        return web.json_response({"offset":row["size"]})
                raise web.HTTPConflict()
            if offset!=row["size"] or path.stat().st_size!=offset:
                raise web.HTTPConflict()
        elif offset or path.exists():
            raise web.HTTPConflict()
        if db.execute("SELECT COALESCE(SUM(size),0) FROM studio_files WHERE owner=?",(uid,)).fetchone()[0]+len(body)>FILE_LIMIT:
            raise web.HTTPInsufficientStorage(text="Недостаточно места для файлов черновика.")
        if shutil.disk_usage(path.parent).free<2*artwork.GIB+len(body):
            raise web.HTTPInsufficientStorage(text="Не хватает места для черновика.")
        with path.open("ab" if row else "xb") as out:
            out.write(body)
        db.execute("INSERT OR REPLACE INTO studio_files VALUES(?,?,?,?,?)",(ref,uid,end,total,now))
    return web.json_response({"offset":end})


def validate(data):
    """Validate the structure consumed by the editor and collect binary references."""
    refs={}
    def require(ok):
        if not ok:
            raise web.HTTPBadRequest(text="Проверьте содержимое черновика.")
    def integer(x,low,high):
        return type(x) is int and low<=x<=high
    def add(entry,audio):
        require(isinstance(entry,dict))
        f=entry.get("file")
        require(isinstance(f,dict) and isinstance(f.get("name"),str) and len(f["name"])<=512)
        require(integer(f.get("size"),1,artwork.MAX_AUDIO if audio else artwork.MAX_LABEL))
        require(isinstance(f.get("type"),str) and len(f["type"])<=100)
        require(not f["type"] or re.fullmatch(r"(?:audio|image|application)/[a-zA-Z0-9.+_-]+",f["type"]))
        refs[key(f.get("id"))]=f["size"]
    require(isinstance(data,dict) and integer(data.get("idx"),0,10000))
    require(integer(data.get("kit"),0,2) and integer(data.get("side"),0,1) and integer(data.get("paper"),0,1))
    require(data.get("rpm") in (45,100/3) and data.get("panel") in ("0","1"))
    require(isinstance(data.get("items"),list) and 1<=len(data["items"])<=100)
    for item in data["items"]:
        require(isinstance(item,dict) and integer(item.get("color"),1,10**9) and integer(item.get("quantity"),1,10**6))
    require(isinstance(data.get("musicUrl"),str) and len(data["musicUrl"])<=800)
    for name in ("art","queues","settings","positions"):
        require(isinstance(data.get(name),list) and len(data[name])==2)
    for line in data["art"]:
        require(isinstance(line,list) and len(line)==2)
        for obj in line:
            if obj is not None:
                add(obj,False)
                for prop in ("zoom","dx","dy"):
                    require(type(obj.get(prop)) in (int,float) and -100000<=obj[prop]<=100000)
    for i,side in enumerate(data["queues"]):
        require(isinstance(side,list) and len(side)<=30 and integer(data["positions"][i],0,30))
        config=data["settings"][i]
        require(isinstance(config,dict) and type(config.get("gap")) in (int,float) and 0<=config["gap"]<=15)
        for track in side:
            add(track,True)
            require(type(track.get("duration")) in (int,float) and 0<track["duration"]<=86400)
    return refs


async def change(request):
    import shop
    uid=identity(request)
    data=await shop.payload(request)
    ref=key(data.get("id"))
    revision=data.get("revision")
    remove=request.path.endswith("/remove")
    if type(revision) is not int or revision<0 or (remove and not revision):
        raise web.HTTPBadRequest()
    now=int(time.time())
    with closing(database.get_connection()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        other=account_links.shared(db,uid)
        if revision:
            row=authorised(db,uid,ref)
            if revision!=row["revision"]:
                raise web.HTTPConflict(text="Черновик уже изменён на другом устройстве. Сохраните свою версию отдельно.")
        elif db.execute("SELECT 1 FROM studio_drafts WHERE id=?",(ref,)).fetchone():
            raise web.HTTPConflict(text="Этот черновик уже существует.")
        elif db.execute("SELECT COUNT(*) FROM studio_drafts WHERE owner=?",(uid,)).fetchone()[0]>=100:
            raise web.HTTPConflict(text="В профиле 100 черновиков. Удалите ненужные.")
        if remove:
            db.execute("DELETE FROM studio_drafts WHERE id=?",(ref,))
            db.execute("DELETE FROM studio_refs WHERE draft=?",(ref,))
            return web.json_response({"ok":True})
        refs=validate(data.get("project"))
        for file,size in refs.items():
            f=db.execute("SELECT * FROM studio_files WHERE id=? AND owner IN (?,?) AND size=? AND total=?",
                         (file,uid,other,size,size)).fetchone()
            if not f or not (root()/file).is_file():
                raise web.HTTPConflict(text="Файл не загружен. Сохраните черновик ещё раз.")
        project=json.dumps(data["project"],ensure_ascii=False,allow_nan=False)
        db.execute("""INSERT INTO studio_drafts VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
            revision=excluded.revision,modified=excluded.modified,project=excluded.project""",
                   (ref,uid,revision+1,now,project,int(data.get("manual") is True)))
        db.execute("DELETE FROM studio_refs WHERE draft=?",(ref,))
        db.executemany("INSERT INTO studio_refs VALUES(?,?)",[(ref,f) for f in refs])
    return web.json_response({"revision":revision+1,"id":ref})


def routes(app):
    app.router.add_get("/api/drafts",get)
    app.router.add_get("/api/drafts/{draft}",get)
    app.router.add_get("/api/drafts/{draft}/{file}",get)
    app.router.add_post("/api/drafts/file",chunk)
    app.router.add_post("/api/drafts/save",change)
    app.router.add_post("/api/drafts/remove",change)
