"""KROOG recovery kit v1. Run on a trusted host with Python 3.11+ and cryptography.
Supply the ORIGINAL KROOG_WEB_SECRET in the environment or at the hidden prompt.
python recovery.py verify snapshot.kroog
python recovery.py restore snapshot.kroog /new/empty-name
The destination must not exist. Restoring never runs the app or contacts services.
The result contains app/, data/kroog.db, uploads in data/, and manifest.json.
Restore the original service environment separately, set DB_PATH to the recovered
database and keep polling, payment callbacks and auto-update offline until orders,
payments, pending notifications and stock since the snapshot have been reconciled.
Stop the old instance before switching the service to the recovered volume.
"""
import argparse
import asyncio
import getpass
import base64
import hmac
import hashlib
import json
import logging
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import tempfile
import time
import zipfile
from contextlib import closing, suppress

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ROOT = Path(__file__).resolve().parent
MAGIC = b"KROOG01\n"
MB = 1024**2
INTERVAL = 6*3600
DAY = 86400
NAME = re.compile(r"(auto|manual)-(\d{10})-([0-9a-f]{12})\.kroog")
ACCOUNTS = {
    ".kroog-ozon.enc": b"kroog/ozon-delivery/private-app/v1",
    ".kroog-ozon-finance.enc": b"kroog/ozon/finance/v1",
    ".kroog-postal.enc": b"kroog/postal/account/v1",
    ".kroog-cdek.enc": b"kroog/cdek/account/v1",
}
_busy = False
_failed = False
_last_manual = 0


def key(secret, salt):
    if len(secret)<32:
        raise ValueError("Missing recovery secret")
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=MAGIC).derive(secret)


def encrypt(source, target, secret):
    salt,nonce=os.urandom(16),os.urandom(12)
    header=MAGIC+salt+nonce
    enc=Cipher(algorithms.AES(key(secret,salt)),modes.GCM(nonce)).encryptor()
    enc.authenticate_additional_data(header)
    with source.open("rb") as src,target.open("xb") as dst:
        dst.write(header)
        while chunk:=src.read(MB):
            dst.write(enc.update(chunk))
        dst.write(enc.finalize())
        dst.write(enc.tag)
        dst.flush()
        os.fsync(dst.fileno())


def decrypt(source, target, secret):
    with source.open("rb") as src,target.open("xb") as dst:
        header=src.read(len(MAGIC)+28)
        if not header.startswith(MAGIC):
            raise ValueError("Unknown format")
        remaining=src.seek(-16,2)-len(header)
        if remaining<=0:
            raise ValueError("Truncated")
        tag=src.read(16)
        src.seek(len(header))
        dec=Cipher(algorithms.AES(key(secret,header[-28:-12])),modes.GCM(header[-12:],tag)).decryptor()
        dec.authenticate_additional_data(header)
        while remaining:
            chunk=src.read(min(MB,remaining))
            if not chunk:
                raise ValueError("Truncated")
            remaining-=len(chunk)
            dst.write(dec.update(chunk))
        dst.write(dec.finalize())  # authenticate before parsing or extracting anything


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest() if hasattr(hashlib,"file_digest") else hash_stream(f)


def hash_stream(f):
    h=hashlib.sha256()
    while block:=f.read(MB):
        h.update(block)
    return h.hexdigest()


def check_db(folder):
    dbpath=folder/"data/kroog.db"
    with closing(sqlite3.connect(dbpath.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchall()!=[("ok",)]:
            raise ValueError("Database integrity")
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"shop_orders","colors","finance_expenses","label_prints","shop_inquiries"}<=tables:
            raise ValueError("Incomplete database")
        if "review_photos" in tables and any(c[1]=="filename" for c in db.execute("PRAGMA table_info(review_photos)")):
            for (name,) in db.execute("SELECT filename FROM review_photos WHERE filename IS NOT NULL"):
                file = folder/"data/review-media"/name
                if Path(name).name!=name or not file.is_file() or file.stat().st_size==0:
                    raise ValueError("Missing review media")
        for ref,raw in db.execute("SELECT id,details FROM shop_orders"):
            for info in (json.loads(raw).get("files") or {}).values():
                name=info["stored"]
                if not name or Path(name).name!=name:
                    raise ValueError("Invalid artwork name")
                file=folder/"data/uploads"/str(ref)/name
                if not file.is_file() or file.stat().st_size!=info["size"]:
                    raise ValueError("Missing artwork")


def unpack(source, folder, secret):
    plain=folder/".payload"
    decrypt(source,plain,secret)
    with zipfile.ZipFile(plain) as z:
        meta=json.loads(z.read("manifest.json"))
        if meta["format"]!=1 or sorted(z.namelist())!=sorted([*meta["files"],"manifest.json"]):
            raise ValueError("Manifest mismatch")
        if not {"app/main.py","app/miniapp/index.html","app/recovery.py","data/kroog.db"}<=meta["files"].keys():
            raise ValueError("Missing application files")
        for name,expected in meta["files"].items():
            parts=PurePosixPath(name).parts
            if (not parts or parts[0] not in ("app","data") or ".." in parts
                    or "\\" in name or ":" in name or name!=PurePosixPath(name).as_posix()):
                raise ValueError("Unsafe member")
            out=folder.joinpath(*parts)
            out.parent.mkdir(parents=True,exist_ok=True)
            with z.open(name) as src,out.open("xb") as dst:
                shutil.copyfileobj(src,dst,MB)
            if digest(out)!=expected:
                raise ValueError("File mismatch")
        (folder/"manifest.json").write_bytes(z.read("manifest.json"))
    plain.unlink()
    check_db(folder)
    for filename, context in ACCOUNTS.items():
        path=folder/"data"/filename
        if path.exists():
            vault=Fernet(base64.urlsafe_b64encode(hmac.digest(secret,context,"sha256")))
            if not isinstance(json.loads(vault.decrypt(path.read_bytes())),dict):
                raise ValueError("Invalid service settings")
    return meta


def restore(source, secret, destination=None, scratch=None):
    if destination is not None:
        destination=destination.absolute()
        if os.path.lexists(destination):
            raise FileExistsError("Choose a new directory")
        scratch=destination.parent
    with tempfile.TemporaryDirectory(dir=scratch,prefix=".restore-") as tmp:
        folder=Path(tmp)/"verified"
        folder.mkdir(mode=0o700)
        meta=unpack(source,folder,secret)
        if destination is not None:
            if os.path.lexists(destination):
                raise FileExistsError("Choose a new directory")
            folder.rename(destination)
        return meta


def inventory(root, data):
    for sub in ("miniapp","photos","templates"):
        tree=root/sub
        if tree.is_symlink():
            raise ValueError("Unexpected link")
        for f in tree.rglob("*"):
            if f.is_symlink():
                raise ValueError("Unexpected link")
            if f.is_file() and not any(p.startswith(".") for p in f.relative_to(root).parts):
                yield f,"app/"+f.relative_to(root).as_posix()
    for f in [*root.glob("*.py"),root/"requirements.txt",root/"Dockerfile"]:
        if f.is_file() and f.name!="config_local.py" and not f.is_symlink():
            yield f,"app/"+f.name
    for name in ACCOUNTS:
        f=data/name
        if f.is_symlink():
            raise ValueError("Unexpected link")
        if f.is_file():
            yield f,"data/"+name
    media=data/"review-media"
    if media.is_symlink():
        raise ValueError("Unexpected link")
    for f in media.glob("*"):
        if f.is_symlink():
            raise ValueError("Unexpected link")
        if f.is_file() and re.fullmatch(r"[a-f0-9]{32}[.](?:jpg|mp4)",f.name):
            yield f,"data/review-media/"+f.name
    uploads=data/"uploads"
    if uploads.is_symlink():
        raise ValueError("Unexpected link")
    for f in uploads.rglob("*"):
        rel=f.relative_to(data)
        if f.is_symlink():
            raise ValueError("Unexpected link")
        if f.is_file() and rel.parts[1].isdigit():
            yield f,"data/"+rel.as_posix()


def archives(folder):
    return sorted(((int(m[2]),p) for p in folder.iterdir() if (m:=NAME.fullmatch(p.name))
                   and p.is_file() and not p.is_symlink()),reverse=True) if folder.is_dir() else []


def rotate(folder, now):
    # Keep the last day, then a checkpoint per preceding day, up to 7 days.
    days=set()
    manual=0
    for stamp,path in archives(folder):
        age=now-stamp
        if age<0:
            continue
        if path.name.startswith("manual"):
            manual+=1
            keep=manual<=3
        else:
            keep=age<DAY or stamp//DAY not in days
            days.add(stamp//DAY)
        if not keep or age>=7*DAY:
            path.unlink()


def create(dbpath, root, secret, manual=False):
    dbpath=dbpath.resolve(strict=True)
    data=dbpath.parent
    folder=data/".kroog-backups"
    if folder.is_symlink():
        raise ValueError("Unsafe backup folder")
    folder.mkdir(mode=0o700,exist_ok=True)
    folder.chmod(0o700)
    now=int(time.time())
    size=dbpath.stat().st_size
    wal=data/(dbpath.name+"-wal")
    if wal.exists():
        size+=wal.stat().st_size
    size+=sum(f.stat().st_size for f,_ in inventory(root,data))
    if shutil.disk_usage(folder).free < size*4+256*MB:
        raise OSError("Backup disk reserve")
    with tempfile.TemporaryDirectory(dir=folder,prefix=".build-") as tmp:
        work=Path(tmp)
        snap=work/"snapshot.db"
        with closing(sqlite3.connect(dbpath.as_uri()+"?mode=ro",uri=True)) as live, closing(sqlite3.connect(snap)) as copy:
            deadline=time.monotonic()+120
            def progress(*args):
                if time.monotonic()>deadline:
                    raise TimeoutError("Snapshot timed out")
            live.backup(copy,pages=128,progress=progress,sleep=.1)
            copy.execute("PRAGMA journal_mode=DELETE")
        plain=work/"data.zip"
        meta={"format":1,"created":now,"commit":os.getenv("KROOG_COMMIT","image"),"files":{}}
        # Names only. Operational secrets remain in the deployment secret store.
        meta["environment_names"]=sorted(k for k in os.environ if
            k.startswith(("KROOG_SMTP_","KROOG_CDEK_","KROOG_WEB_","KROOG_RK_")) or
            k in ("ADMIN_ID","BOT_TOKEN","CHANNEL_URL","DOMAIN","MANAGER_USERNAME",
                  "MINIAPP_URL","TELEGRAM_PROXY","GOOGLE_SHEETS_ID","GOOGLE_SERVICE_ACCOUNT_JSON"))
        with zipfile.ZipFile(plain,"x",compression=zipfile.ZIP_DEFLATED,compresslevel=2) as z:
            for path,name in [(snap,"data/kroog.db"),*inventory(root,data)]:
                with path.open("rb") as src,z.open(name,"w",force_zip64=True) as dst:
                    h=hashlib.sha256()
                    while block:=src.read(MB):
                        h.update(block)
                        dst.write(block)
                    meta["files"][name]=h.hexdigest()
            z.writestr("manifest.json",json.dumps(meta))
        snap.unlink()
        encrypted=work/"archive"
        encrypt(plain,encrypted,secret)
        plain.unlink()
        encrypted.chmod(0o600)
        restore(encrypted,secret,scratch=work)
        target=folder/(("manual" if manual else "auto")+f"-{now}-{os.urandom(6).hex()}.kroog")
        os.replace(encrypted,target)
        fd=os.open(folder,os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    rotate(folder,now)
    return target


def base():
    import database
    return Path(database.DB_PATH).resolve().parent/".kroog-backups"


def healthy():
    try:
        recent=next((t for t,p in archives(base()) if p.name.startswith("auto-")),0)
    except OSError:
        return False
    return not _failed and 0<=time.time()-recent<INTERVAL+1800


async def run(manual=False, verify=None):
    import database
    global _busy,_failed
    if _busy:
        return
    _busy=True
    try:
        secret=os.environ["KROOG_WEB_SECRET"].encode()
        if verify is None:
            archive=await asyncio.to_thread(create,Path(database.DB_PATH),ROOT,secret,manual)
            _failed=False
            return archive
        else:
            if shutil.disk_usage(base()).free<verify.stat().st_size*3+256*MB:
                raise OSError("Backup disk reserve")
            await asyncio.to_thread(restore,verify,secret,scratch=base())
        return True
    except Exception as exc:
        if verify is None:
            _failed=True
        logging.error("Recovery check failed (%s)",type(exc).__name__)
    finally:
        _busy=False


async def worker(app):
    import offsite
    async def loop():
        started=time.time()
        await asyncio.sleep(10)
        folder=base()
        if folder.is_dir() and not folder.is_symlink():
            for child in folder.iterdir():
                if re.fullmatch(r"\.(?:build|restore)-[a-z0-9_]{8}",child.name) and child.is_dir() and not child.is_symlink():
                    if child.stat().st_mtime<started:
                        shutil.rmtree(child,ignore_errors=True)
        while True:
            try:
                recent=next((t for t,p in archives(base()) if p.name.startswith("auto-")),0)
                if time.time()-recent>=INTERVAL:
                    await run()
            except Exception as exc:
                logging.error("Backup scheduler failed (%s)",type(exc).__name__)
            try:
                offsite.tick()
            except Exception as exc:
                logging.warning("Cloud backup scheduler failed (%s)", type(exc).__name__)
            await asyncio.sleep(300)
    task=asyncio.create_task(loop())
    yield
    # Published archives are atomic. Temporary files are restricted to the service.
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task



_task=None
_last_check=None


async def handle(request):
    from aiohttp import web
    import shop
    import offsite
    global _task,_last_manual,_last_check
    shop.admin(request)
    data=await shop.payload(request)
    op=data.get("op")
    files=archives(base())
    selected=next((p for t,p in files if p.name==data.get("name")),None)
    if op in ("download","verify") and not selected:
        raise web.HTTPNotFound(text="Копия не найдена. Обновите список.")
    if op=="download":
        return web.FileResponse(selected,headers={"Content-Disposition":f'attachment; filename="{selected.name}"',
                    "Content-Type":"application/octet-stream","Cache-Control":"private, no-store"})
    cloud_op = op in ("cloud-connect", "cloud-now", "cloud-off")
    if cloud_op or op in ("create","verify"):
        if _busy or _task and not _task.done() or offsite.busy():
            raise web.HTTPConflict(text="Дождитесь завершения текущей проверки.")
    if cloud_op:
        offsite.request(op, data)
    elif op in ("create","verify"):
        if op=="create":
            if time.monotonic()-_last_manual<60 and _last_manual:
                raise web.HTTPTooManyRequests(text="Новую копию можно создать через минуту.")
            _last_manual=time.monotonic()
        _last_check=None
        async def job():
            global _last_check
            success=await run(manual=True,verify=selected if op=="verify" else None)
            _last_check=("Проверка восстановления пройдена." if op=="verify" else "Копия создана и проверена.") if success else "Проверка не пройдена. Проверьте место на диске и журнал сервера."
        _task=asyncio.create_task(job())
    elif op!="list":
        raise web.HTTPBadRequest()
    return web.json_response({"items":[dict(name=p.name,stamp=t,size=p.stat().st_size) for t,p in files],
            "busy":_busy or bool(_task and not _task.done()),"message":_last_check,"healthy":healthy(),
            "cloud":offsite.status()},headers={"Cache-Control":"private, no-store"})


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action",choices=("verify","restore"))
    cli.add_argument("archive",type=Path)
    cli.add_argument("destination",type=Path,nargs="?")
    args=cli.parse_args()
    if (args.action=="restore")!=(args.destination is not None):
        cli.error("Only restore requires a new destination")
    original=os.environ.get("KROOG_WEB_SECRET") or getpass.getpass("KROOG_WEB_SECRET: ")
    result=restore(args.archive.resolve(),original.encode(),args.destination)
    print("Verified",len(result["files"]),"files, commit",result["commit"])
