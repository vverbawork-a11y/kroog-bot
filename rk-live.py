"""One-time Robokassa setup for the KROOG VPS. No payments or network requests to Robokassa."""
import fcntl
import getpass
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import urllib.request
import warnings

ENV = Path("/etc/kroog-rk-live.env")
DROP = Path("/etc/systemd/system/kroog.service.d/99-kroog-rk-live.conf")
TEST = Path("/etc/kroog-rk-test.env")


def service(*args):
    subprocess.run(["/usr/bin/systemctl", *args], check=True, timeout=100)


def ready():
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for port, route in ((3000, "/api/release"), (8091, "/robokassa/pay")):
        with opener.open(f"http://127.0.0.1:{port}{route}", timeout=4) as response:
            if response.status != 200 or response.geturl()!=f"http://127.0.0.1:{port}{route}":
                raise RuntimeError("Unexpected server response")
            if port == 3000:
                enabled = json.load(response)["online_payment"]
    return enabled


def write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def encode(value):
    return '"' + value.replace(chr(92), chr(92)*2).replace('"', chr(92)+'"') + '"'


def configure():
    service("is-active","--quiet","kroog")
    if ready() is not False or any(p.exists() or p.is_symlink() for p in (ENV,DROP)) or not TEST.is_file():
        raise SystemExit("Проверьте текущий режим. Конфигурация не изменена.")
    print("КРУГ · kroogvinyl · Robokassa")
    print("Магазин активирован, рабочий алгоритм SHA256, Робочеки СМЗ подключены и разрешены в Мой налог.")
    print("При подтверждении будут включены реальные счета. Магазин кратковременно перезапустится.")
    if input("Если всё выполнено, введите LIVE: ").strip()!="LIVE":
        raise SystemExit("Настройки не изменены.")
    warnings.simplefilter("error", getpass.GetPassWarning)
    test = TEST.read_text().splitlines()
    keys = []
    for n in (1,2):
        value = getpass.getpass(f"Основной пароль #{n} (ввод скрыт): ")
        if (not 8<=len(value)<=256 or not value.isprintable() or value!=value.strip()
                or value in keys or any(line.partition("=")[2] in (value,encode(value)) for line in test)):
            raise SystemExit("Проверьте основные пароли. Тестовые и одинаковые пароли не подходят.")
        if value!=getpass.getpass(f"Повторите основной пароль #{n}: "):
            raise SystemExit("Пароли не совпали. Настройки не изменены.")
        keys.append(value)
    data = "KROOG_RK_MODE=live\nKROOG_RK_SMZ=enabled\n"
    for n,value in enumerate(keys,1):
        data += f"KROOG_RK_LIVE_{n}={encode(value)}\n"
    DROP.parent.mkdir(parents=True,exist_ok=True)
    try:
        write(ENV,data.encode())
        write(DROP,f"[Service]\nEnvironmentFile={ENV}\n".encode())
        service("daemon-reload")
        service("restart","kroog")
        for _ in range(60):
            time.sleep(2)
            try:
                if ready() is True:
                    print("KROOG LIVE OK · Сервер принимает рабочие настройки. Платёж не проводился.")
                    return
            except (OSError,ValueError,RuntimeError,KeyError):
                continue
        raise RuntimeError("Startup timeout")
    except BaseException:
        DROP.unlink(missing_ok=True)
        ENV.unlink(missing_ok=True)
        service("daemon-reload")
        service("restart","kroog")
        print("Рабочие настройки сняты, запрошен перезапуск с прежними настройками.")
        raise


if __name__=="__main__":
    if os.geteuid() or not os.isatty(0):
        raise SystemExit("Нужен терминал VPS от root.")
    os.umask(0o077)
    with open("/run/kroog-rk-setup.lock","a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        configure()
