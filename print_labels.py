"""Authenticated print batches. No posting, payment or inventory mutations."""
import asyncio
import base64
import hashlib
import io
import json
import re
import threading
import time
import zlib
from contextlib import closing
from pathlib import Path

from aiohttp import web
import database
import ozon_checkout

ROOT = Path(__file__).resolve().parent
CARRIERS = {"postal":"Почта России", "ozon":"Ozon", "cdek":"СДЭК", "pickup":"Самовывоз"}
_render_lock = threading.Lock()
_batch = asyncio.Lock()


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS label_prints(
        ref INTEGER NOT NULL, kind TEXT NOT NULL, stamp TEXT NOT NULL,
        printed INTEGER NOT NULL, PRIMARY KEY(ref,kind,stamp))""")


def key(ref, kind, number=""):
    stamp = hashlib.sha256(f"{ref}/{kind}/{number}".encode()).hexdigest()[:24]
    return f"{ref}-{kind}-{stamp}"


def queue(db):
    import shop
    marks = {f"{r[0]}-{r[1]}-{r[2]}" for r in db.execute("SELECT ref,kind,stamp FROM label_prints")}
    items = []
    for row in shop.production_queue(db):
        ref = row["id"]
        def add(kind, number=""):
            token = key(ref,kind,number)
            items.append(dict(key=token, ref=ref, kind=kind, printed=token in marks,
                              carrier=row["carrier"], number=number, rush=row["rush"],
                              color=row["color"], quantity=row["quantity"]))
        add("work")
        if row["carrier"] not in ("ozon","postal"):
            continue
        shipping = ozon_checkout.record(db,ref)
        if shipping and shipping["order_number"]:
            for p in json.loads(shipping["packages"]):
                if p.get("number") and p["status"]=="ready_for_shipping":
                    add("ship",str(p["number"]))
    return items


def select(db, keys):
    if (not isinstance(keys,list) or not keys or not all(isinstance(k,str) for k in keys)
            or len(keys)!=len(set(keys))):
        raise web.HTTPBadRequest(text="Выберите этикетки.")
    wanted=set(keys)
    rows=[r for r in queue(db) if r["key"] in wanted]
    if len(rows)!=len(keys) or len({r["kind"] for r in rows})!=1:
        raise web.HTTPConflict(text="Состав очереди изменился. Обновите список этикеток.")
    return rows


def work_data(db, ref):
    r=db.execute("""SELECT o.details,o.display_no,p.name,d.fields FROM live_orders o
        LEFT JOIN customer_profiles p ON p.user_id=o.user_id
        LEFT JOIN shop_delivery d ON d.order_id=o.id WHERE o.id=?""",(ref,)).fetchone()
    data=json.loads(r["details"])
    name=r["name"] or data.get("buyer_name")
    if not name and r["fields"]:
        name=json.loads(r["fields"]).get("name")
    if not name and data.get("oz_fee"):
        shipping=ozon_checkout.view(db,ref,True)
        name=shipping and shipping["name"]
    contact=data.get("contact") or ""
    return dict(display=r["display_no"], buyer=name or (contact if contact.startswith("@") else "Заказ с сайта"),
                rpm=data.get("rpm",33), durations=data.get("durations") or [],
                label=data.get("label"),sleeve=data.get("sleeve"))


async def label(item):
    ref=item["ref"]
    if ref in ozon_checkout._busy:
        raise web.HTTPConflict(text="Обновляется отправление. Попробуйте через минуту.")
    ozon_checkout._busy.add(ref)
    try:
        # Only the read-only PDF operation can be issued here.
        response=await ozon_checkout.dispatch(ref,{"op":"label","number":item["number"]},item["carrier"]=="postal")
        return response.body
    finally:
        ozon_checkout._busy.discard(ref)


async def handle(request):
    import shop
    shop.admin(request)
    data=await shop.payload(request)
    op=data.get("op")
    with closing(database.get_connection()) as db,db:
        if op=="list":
            return web.json_response({"items":queue(db)})
        if op=="mark":
            db.execute("BEGIN IMMEDIATE")
        rows=select(db,data.get("keys"))
        if op=="mark" and type(data.get("printed")) is bool:
            for item in rows:
                values=(item["ref"],item["kind"],item["key"].split("-")[-1])
                if data["printed"]:
                    db.execute("INSERT OR REPLACE INTO label_prints VALUES(?,?,?,?)",(*values,int(time.time())))
                else:
                    db.execute("DELETE FROM label_prints WHERE ref=? AND kind=? AND stamp=?",values)
            return web.json_response({"items":queue(db)})
        if op!="pdf":
            raise web.HTTPBadRequest()
        kind=rows[0]["kind"]
        if kind=="work":
            for item in rows:
                item.update(work_data(db,item["ref"]))
    if _batch.locked():
        raise web.HTTPConflict(text="Уже готовится PDF. Дождитесь окончания.")
    async with _batch:
        if kind=="ship":
            async def fetch(group):
                # Multiple packages of a single order share the posting lock.
                for item in group:
                    try:
                        item["pdf"]=await label(item)
                    except web.HTTPException as e:
                        raise web.HTTPConflict(text=f'Ярлык {item["number"]} · {e.text}') from None
            groups={}
            for item in rows:
                groups.setdefault(item["ref"],[]).append(item)
            jobs=list(groups.values())
            for i in range(0,len(jobs),3):
                results=await asyncio.gather(*(fetch(g) for g in jobs[i:i+3]),return_exceptions=True)
                for result in results:
                    if isinstance(result,BaseException):
                        raise result
        try:
            pdf=await asyncio.to_thread(render,rows)
        except ValueError as exc:
            raise web.HTTPConflict(text="Не удалось разместить ярлык на 100 × 150 мм. Откройте оригинал из карточки заказа.") from exc
        with closing(database.get_connection()) as db:
            select(db,data["keys"])
    return web.Response(body=pdf,content_type="application/pdf",headers={
        "Content-Disposition":f'attachment; filename="KROOG-{kind}-100x150.pdf"',
        "Cache-Control":"private, no-store"})


def fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    if "KroogBold" in pdfmetrics.getRegisteredFontNames():
        return
    _,regular,bold=(ROOT/"templates/label-fonts.txt").read_text().split("\n---\n")
    for name,encoded in (("Kroog",regular),("KroogBold",bold)):
        pdfmetrics.registerFont(TTFont(name,io.BytesIO(zlib.decompress(base64.b64decode(encoded)))))


def logo(c):
    # The shop mark uses only absolute SVG paths.
    svg=(ROOT/"miniapp/assets/kroog-logo.svg").read_text()
    d=re.search(r' d="([^"]+)"',svg)[1]
    tokens=iter(re.findall(r"[MCLHVZ]|-?\d+(?:\.\d+)?(?:e[+-]?\d+)?",d))
    path=c.beginPath()
    for cmd in tokens:
        if cmd=="Z":
            path.close()
        elif cmd=="C":
            pts=[float(next(tokens)) for _ in range(6)]
            path.curveTo(*pts)
            x,y=pts[-2:]
        else:
            if cmd!="V":
                x=float(next(tokens))
            if cmd!="H":
                y=float(next(tokens))
            (path.moveTo if cmd=="M" else path.lineTo)(x,y)
    c.saveState()
    c.translate(6,144)
    c.scale(29/731.094,-29/731.094)
    c.drawPath(path,stroke=0,fill=1)
    c.restoreState()


def work_page(c,item):
    from reportlab.graphics.barcode import qrencoder
    from reportlab.lib.units import mm
    from reportlab.pdfbase.pdfmetrics import stringWidth
    fonts()
    c.scale(mm,mm)
    def text(x,y,value,size=10,bold=False,width=88):
        font="KroogBold" if bold else "Kroog"
        s=" ".join(str(value).split())
        size=min(size,width*mm/max(1,stringWidth(s,font,1)))
        c.setFont(font,size/mm)
        c.drawString(x,y,s)
    def rule(y):
        c.setLineWidth(.3)
        c.line(6,y,94,y)
    logo(c)
    text(46,137,"ПРОИЗВОДСТВО",12,True,47)
    rule(130)
    text(6,116,"№ "+str(item["display"]),32,True,51)
    if item["rush"]:
        c.rect(58,115,36,10,fill=1,stroke=0)
        c.setFillGray(1)
        text(60,118.3,"ВНЕ ОЧЕРЕДИ",11,True,32)
        c.setFillGray(0)
    text(6,106,item["buyer"],15,True)
    rule(101)
    text(6,94,"ВИНИЛ   /   12″",9,True)
    text(63,94,str(item["quantity"])+" шт.",14,True,31)
    colors=item["color"].split(", ")
    lines=[]
    for color in colors:
        if lines and len(lines[-1])+len(color)<33:
            lines[-1]+=", "+color
        else:
            lines.append(color)
    if len(lines)>8:
        lines=lines[:7]+["Все цвета — в карточке по QR-коду"]
    for i,line in enumerate(lines):
        text(6,91-(i+.82)*min(7,25/len(lines)),line,min(14,58/len(lines)),True)
    rule(65)
    text(6,57,"33⅓ RPM" if item["rpm"]==33 else "45 RPM",13,True,33)
    for i,side in enumerate("AB"):
        times=item["durations"]
        value=times[i] if len(times)>i else None
        text(42+27*i,57,side+"   "+(value or "—"),12,True,25)
    rule(52)
    text(6,44,"ПЕЧАТЬ",9,True)
    text(6,37,"Конверт   "+("да" if item["sleeve"] else "нет"),12,True,51)
    text(6,30,"Яблоки     "+("да" if item["label"] else "нет"),12,True,51)
    text(6,18,"ПОЛУЧЕНИЕ",9,True)
    text(6,10,CARRIERS[item["carrier"]],14,True,52)
    qr=qrencoder.QRCode(None,qrencoder.QRErrorCorrectLevel.M)
    qr.addData("https://kroogvinyl.ru/?order="+str(item["ref"]))
    qr.make()
    n=len(qr.modules)
    unit=(232//n)/8
    for i,row in enumerate(qr.modules):
        for j,black in enumerate(row):
            if black:
                c.rect(64+j*unit,14+(n-1-i)*unit,unit,unit,fill=1,stroke=0)
    text(64,7,"Карточка заказа",8,False,30)


def shipping_page(c,data):
    import pypdfium2 as pdfium
    from PIL import Image,ImageOps
    from reportlab.lib.utils import ImageReader
    from reportlab.lib.units import mm
    # Keep the complete carrier artwork, including all barcode margins.
    try:
        document=pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        raise ValueError("invalid PDF") from exc
    with document as doc:
        if len(doc)!=1:
            raise ValueError("multi-page carrier form")
        page=doc[0]
        w,h=page.get_size()
        if not (20<min(w,h) and max(w,h)<1500):
            raise ValueError("bad dimensions")
        scale=2300/max(w,h)
        image=page.render(scale=scale,grayscale=True).to_pil().copy()
    bounds=ImageOps.invert(image).point(lambda x:255 if x>35 else 0).getbbox()
    if not bounds:
        raise ValueError("empty label")
    image=image.crop(bounds)
    if image.width>image.height:
        image=image.transpose(Image.Transpose.ROTATE_90)
    factor=min(1,8/(mm*scale))
    image.thumbnail((min(752,round(image.width*factor)),min(1152,round(image.height*factor))),Image.Resampling.LANCZOS)
    c.drawImage(ImageReader(image),((800-image.width)//2)*mm/8,((1200-image.height)//2)*mm/8,
                image.width*mm/8,image.height*mm/8)


def render(items):
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.units import mm
    with _render_lock:
        stream=io.BytesIO()
        c=Canvas(stream,pagesize=(100*mm,150*mm),pageCompression=1)
        c.setTitle("KROOG / 100 x 150 mm")
        for item in items:
            if item["kind"]=="work":
                work_page(c,item)
            else:
                shipping_page(c,item["pdf"])
            c.showPage()
        c.save()
        return stream.getvalue()
