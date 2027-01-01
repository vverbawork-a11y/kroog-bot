"""KROOG: isolated, visible browser for a single owner's NPD sales.

No login automation, CAPTCHA solving, browser credential extraction, direct tax
API login or raw sale submission. Only the official web form makes the sale.
"""
import datetime as dt
import decimal
import fcntl
import getpass
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib import request, error
from urllib.parse import urlsplit

FNS="https://lknpd.nalog.ru"
SERVER="https://kroogvinyl.ru/api/receipt-device"
MSK=dt.timezone(dt.timedelta(hours=3))
HOME=Path.home()/".kroog-receipts"
KEY=HOME/"device.json"
LOCK=HOME/"run.lock"
ADD=re.compile(r"^\s*(?:\+\s*)?(?:добавить продажу|новая продажа|создать продажу)\s*$",re.I)
ISSUE=re.compile(r"^\s*выдать чек\s*$",re.I)
PERSON=re.compile(r"^\s*(?:физическое лицо|физическому лицу)\s*$",re.I)
MORE=re.compile(r"^\s*(?:\+\s*)?добавить позицию\s*$",re.I)
TITLE=re.compile(r"^Изготовление виниловых пластинок по индивидуальному заказу K-[A-Z]{4,14}$")
RID=re.compile(r"[a-zA-Z0-9_-]{6,64}")
SALE_PATH="/api/v1/income"
NOTES={
    "login":"Войди сам на странице ФНС и открой «Выручку». Пройди капчу, если её предложат.",
    "form":"Не удалось проверить форму. Открой «Выручку» в этом окне.",
    "seller":"В этом окне другой ИНН. Войди в кабинет владельца мастерской.",
    "ok":"Программа на связи. В «КРУГе» выбери авточек через браузер и нажми «Применить».",
    "check":"Проверь последний платёж и чек. Перезапусти программу после сверки.",
}


class Stop(Exception):
    pass


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self,*a,**kw):
        return None


def send(key,op,**data):
    req=request.Request(SERVER,data=json.dumps(dict(data,op=op)).encode(),
        headers={"Authorization":"Bearer "+key,"Content-Type":"application/json"})
    try:
        with request.build_opener(NoRedirect,request.ProxyHandler({})).open(req,timeout=7) as r:
            if r.status!=200:
                raise OSError
            return json.loads(r.read(8192))
    except error.HTTPError as e:
        if e.code in (401,403):
            raise Stop("Устройство отключено или код истёк. Запроси новый код и подключи заново.") from None
        raise OSError from None


def pair():
    if not sys.stdin.isatty():
        raise Stop("Запусти подключение в Терминале.")
    print("В «КРУГе» открой Онлайн-оплату → Авточеки на компьютере → Получить код.")
    code=getpass.getpass("Вставь код подключения «КРУГа» и нажми Enter (символы не видны) > ").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{32}",code):
        raise Stop("Это должен быть одноразовый код из «КРУГа». Коды СМС здесь не нужны.")
    info=send(code,"pair")
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}",info["device"]) or not re.fullmatch("[0-9]{12}",info["seller"]):
        raise Stop("Сбой подключения. Отключи устройство в админке и повтори.")
    tmp=KEY.with_suffix(".tmp")
    tmp.write_text(json.dumps(info),encoding="utf-8")
    tmp.replace(KEY)
    print("Устройство подключено. Данные входа в ФНС вводи только на lknpd.nalog.ru.")


def cents(value):
    n=decimal.Decimal(str(value).replace(" ","").replace("\u00a0","").replace("\u202f","").replace(",","."))
    if not n.is_finite() or not 0<n<10000000 or n*100!=int(n*100):
        raise ValueError
    return int(n*100)


def expected(sale,seller):
    if (seller!=sale["seller"] or not re.fullmatch(r"[0-9]{12}",seller)
            or not re.fullmatch(r"[A-Za-z0-9_-]{32}",sale["job"])
            or not -25<=time.time()-sale["paid"]<=120):
        raise ValueError
    items=sale["items"]
    if len(items) not in (1,2) or not TITLE.fullmatch(items[0]["name"]):
        raise ValueError
    if len(items)==2 and items[1]["name"] not in ("Доставка СДЭК","Доставка Почтой России","Доставка Ozon","Доставка"):
        raise ValueError
    if any(i["quantity"]!=1 for i in items) or sum(cents(i["amount"]) for i in items)!=cents(sale["total"]):
        raise ValueError
    paid=dt.datetime.fromtimestamp(sale["paid"],MSK).date()
    if paid!=dt.datetime.now(MSK).date():
        raise ValueError
    return paid


def correct(body,sale,seller):
    """Read only the proposed transaction, never request headers or login fields."""
    try:
        paid=expected(sale,seller)
        when=dt.datetime.fromisoformat(body["operationTime"].replace("Z","+00:00"))
        customer=body["client"]
        if (when.tzinfo is None or when.astimezone(MSK).date()!=paid
                or customer["incomeType"]!="FROM_INDIVIDUAL" or customer.get("inn")
                or customer.get("displayName") or customer.get("contactPhone")
                or body.get("ignoreMaxTotalIncomeRestriction") or body.get("cancelled")
                or cents(body["totalAmount"])!=cents(sale["total"])):
            return False
        lines=body["services"]
        return len(lines)==len(sale["items"]) and all(
            p["name"]==q["name"] and decimal.Decimal(str(p.get("quantity",1)))==1
            and cents(p["amount"])==cents(q["amount"]) for p,q in zip(lines,sale["items"]))
    except (LookupError,TypeError,ValueError,AttributeError,OverflowError,decimal.DecimalException):
        return False


def official(p):
    return p.url.startswith(FNS+"/")


def identify(p,seller):
    if not official(p) or "/auth/" in p.url:
        return "login"
    body=p.locator("body").inner_text(timeout=2500)
    inns=set(re.findall(r"ИНН[\s:№]*(\d{12})(?!\d)",body,re.I))
    if not inns:
        return "login"
    return "ok" if inns=={seller} else "seller"


def fields(p):
    # Labels in the desktop cabinet are not always native HTML labels.
    # Accept the known column order only when labels and date are present.
    text=p.locator("body").inner_text(timeout=2500)
    if (not re.search("наименование",text,re.I) or not re.search("стоимость|сумма",text,re.I)
            or not re.search("дата продажи",text,re.I)):
        raise ValueError
    found=[]
    dates=[]
    for elem in p.locator("input:visible").all():
        kind=(elem.get_attribute("type") or "text").lower()
        if kind in ("radio","checkbox","submit","button"):
            continue
        if kind not in ("text","number","tel","date"):
            raise ValueError
        val=elem.input_value().strip()
        if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2}",val):
            dates.append(val)
        elif elem.is_editable():
            found.append(elem)
    now=dt.datetime.now(MSK).date()
    if not dates:
        dates=re.findall(r"дата продажи[\s:]*([0-9]{2}\.[0-9]{2}\.[0-9]{4})",text,re.I)
    if len(dates)!=1 or dates[0] not in (now.strftime("%d.%m.%Y"),now.isoformat()):
        raise ValueError
    return found


def new_form(p,seller):
    p.goto(FNS+"/",wait_until="domcontentloaded",timeout=13000)
    p.get_by_text(ADD).first.wait_for(state="visible",timeout=9000)
    if identify(p,seller)!="ok":
        raise ValueError
    p.get_by_text(ADD).first.click()
    p.get_by_text(ISSUE).first.wait_for(state="visible")
    if not official(p):
        raise ValueError
    person=p.get_by_text(PERSON).first
    person.wait_for(state="visible")
    if person.is_enabled():
        person.click()
    p.wait_for_timeout(240)
    inputs=fields(p)
    if (len(inputs)!=2 or inputs[0].input_value() or
            inputs[1].input_value().strip() not in ("","0","0,00","0.00")):
        raise ValueError


def prepare(p,sale,seller):
    expected(sale,seller)
    if len(sale["items"])==2:
        p.get_by_text(MORE).first.click()
        p.wait_for_timeout(240)
    inputs=fields(p)
    if len(inputs)!=len(sale["items"])*2:
        raise ValueError
    for i,item in enumerate(sale["items"]):
        title,amount=inputs[i*2:i*2+2]
        if title.input_value() or amount.input_value().strip() not in ("","0","0,00","0.00"):
            raise ValueError
        title.fill(item["name"])
        n=cents(item["amount"])
        amount.focus()
        amount.press("ControlOrMeta+a")
        if amount.get_attribute("type")=="number":
            amount.fill(f"{n//100}.{n%100:02d}")
        else:
            amount.press_sequentially(str(n//100)+((",%02d"%(n%100)) if n%100 else ""),delay=25)
        amount.press("Tab")
    p.wait_for_timeout(220)
    for i,item in enumerate(sale["items"]):
        if (inputs[2*i].input_value()!=item["name"] or
                cents(inputs[2*i+1].input_value().strip(" ₽"))!=cents(item["amount"])):
            raise ValueError
    if identify(p,seller)!="ok":
        raise ValueError


class SaleGuard:
    """Only one write from the official form, after a durable server reservation."""
    def __init__(self,p,key,seller,sale):
        self.page,self.key,self.seller,self.sale=p,key,seller,sale
        self.sent=False
        self.allow=False
        self.authorized=False

    def intercept(self,route):
        req=route.request
        url=urlsplit(req.url)
        path=url.path.rstrip("/")
        if req.method in ("GET","OPTIONS","HEAD"):
            return route.fallback()
        if url.netloc!="lknpd.nalog.ru" or url.scheme!="https":
            return route.abort()
        # Authentication, initiated by the official application, remains opaque.
        if req.method=="POST" and (path in ("/api/v1/incomes","/api/v1/auth/token","/api/v1/auth/refresh")):
            return route.fallback()
        if (not self.allow or self.sent or path!=SALE_PATH or req.method!="POST"
                or not official(self.page) or req.frame!=self.page.main_frame):
            return route.abort()
        self.sent=True
        try:
            if not correct(req.post_data_json,self.sale,self.seller):
                return route.abort()
            result=send(self.key,"authorize",job=self.sale["job"],seller=self.seller,
                        cents=cents(self.sale["total"]),title=self.sale["items"][0]["name"])
            if result.get("authorized") is not True:
                return route.abort()
        except Exception:
            return route.abort()
        self.authorized=True
        return route.fallback()


def operate(context,key,seller,sale=None):
    # The login tab is left alone. All order work uses a fresh isolated tab.
    p=context.new_page()
    try:
        p.set_default_timeout(4500)
        guard=SaleGuard(p,key,seller,sale)
        p.route("**/*",guard.intercept)
        new_form(p,seller)
        if not sale:   # A dry preflight never clicks the issue button.
            return
        prepare(p,sale,seller)
        def response(r):
            return (r.request.method=="POST" and r.url.split("?")[0].rstrip("/")==FNS+SALE_PATH)
        with p.expect_response(response,timeout=14000) as result:
            guard.allow=True
            p.get_by_text(ISSUE).first.click()
        reply=result.value
        if not guard.authorized or not reply.ok:
            raise ValueError
        rid=reply.json()["approvedReceiptUuid"]
        if not isinstance(rid,str) or not RID.fullmatch(rid):
            raise ValueError
        for i in range(3):
            try:
                if send(key,"done",job=sale["job"],receipt=rid).get("ok"):
                    return
            except OSError:
                time.sleep(1)
        raise ValueError
    finally:
        p.close()


def run():
    from playwright.sync_api import sync_playwright, Error as BrowserError
    params=json.loads(KEY.read_text(encoding="utf-8"))
    key,seller=params["device"],params["seller"]
    with sync_playwright() as pw:
        options=dict(headless=False,chromium_sandbox=True,accept_downloads=False,service_workers="block",
                     locale="ru-RU",timezone_id="Europe/Moscow",viewport={"width":1280,"height":860})
        if sys.platform=="darwin":
            options["channel"]="chrome"
        ctx=pw.chromium.launch_persistent_context(str(HOME/"profile"),**options)
        try:
            login=ctx.pages[0] if ctx.pages else ctx.new_page()
            login.goto(FNS+"/",wait_until="domcontentloaded",timeout=45000)
            last=""
            preflight=0
            blocked=False
            failed_until=0
            while not login.is_closed():
                try:
                    status=identify(login,seller)
                    if status!="ok":
                        preflight=0
                    elif blocked:
                        status="check"
                    elif time.monotonic()<failed_until:
                        status="form"
                    elif time.monotonic()>=preflight:
                        try:
                            operate(ctx,key,seller)
                            preflight=time.monotonic()+600
                        except Exception:
                            status="form"
                            preflight=0
                            failed_until=time.monotonic()+60
                    if status!=last:
                        print(NOTES[status],flush=True)
                        last=status
                    result=send(key,"poll",seller=seller,state=status)
                    sale=result.get("sale")
                    if sale and status=="ok":
                        try:
                            operate(ctx,key,seller,sale)
                            print("Чек ФНС принят. «КРУГ» отправит его покупателю.",flush=True)
                        except Exception:
                            blocked=True
                            print(NOTES["check"],flush=True)
                            send(key,"stop",job=sale["job"])
                    login.wait_for_timeout(4000 if status=="ok" else 12000)
                except Stop:
                    raise
                except BrowserError:
                    if login.is_closed():
                        break
                    preflight=0
                    time.sleep(3)
                except (OSError,ValueError):
                    print("Нет ответа «КРУГа». Повторим проверку связи.",flush=True)
                    login.wait_for_timeout(10000)
        finally:
            try:
                send(key,"poll",state="offline")
            except Exception:
                pass
            ctx.close()


if __name__=="__main__":
    os.umask(0o077)
    HOME.mkdir(mode=0o700,exist_ok=True)
    if HOME.is_symlink() or HOME.stat().st_uid!=os.getuid() or os.getuid()==0:
        sys.exit("Запусти программу из своего профиля обычного пользователя.")
    HOME.chmod(0o700)
    with LOCK.open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit("Программа уже открыта.")
        try:
            if "--pair" in sys.argv or not KEY.exists():
                pair()
            if "--pair" not in sys.argv:
                run()
        except Stop as e:
            sys.exit(str(e))
        except KeyboardInterrupt:
            pass
        except Exception as e:
            sys.exit("Работа остановлена. Проверь соединение и браузер. Диагностика — "+type(e).__name__)
