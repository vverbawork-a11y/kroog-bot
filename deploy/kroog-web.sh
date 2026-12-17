#!/bin/bash
set -Eeuo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin
umask 077
[[ $EUID == 0 ]] || exit 1
exec 8>/run/kroog-web-install.lock
flock -n 8 || exit 1
domain=kroogvinyl.ru
root=/var/www/kroog-acme
conf=/etc/nginx/conf.d/kroogvinyl.ru.conf
cert=/etc/letsencrypt/live/$domain
envfile=/etc/kroog-web.env
drop=/etc/systemd/system/kroog.service.d/90-website.conf
check(){ curl --noproxy '*' -fsS --max-time 6 "$@"; }
live(){ check http://127.0.0.1:8091/ | grep 'data-website="true"' >/dev/null; }
public(){ check --resolve "$domain:443:127.0.0.1" "https://$domain/" ; }
systemctl is-active --quiet kroog
nginx -t
check http://127.0.0.1:3000/api/release | python3 -c 'import json,sys; print("Mini App",json.load(sys.stdin)["release"])'
if [[ ${1:-tls} == activate ]]; then
    [[ -s "$cert/fullchain.pem" ]]
    [[ -f $conf && ! -e $envfile && ! -e $drop ]] || { echo 'Check existing configuration'; exit 1; }
    python3 - "$envfile" <<'PY'
import os,sys,ssl,secrets,smtplib,getpass,re
with open('/dev/tty','r') as tty:
    def ask(prompt):
        print(prompt,flush=True)
        return tty.readline().strip()
    host=ask('SMTP host (SSL 465):')
    user=ask('Sender email / SMTP login:')
    if not re.fullmatch(r'[A-Za-z0-9.-]+',host) or not re.fullmatch(r'[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+',user):
        sys.exit('Check host and email')
    password=getpass.getpass('SMTP app password: ')
    if not password or any(ord(c)<32 for c in password):
        sys.exit('Invalid password')
    try:
        with smtplib.SMTP_SSL(host,465,timeout=12,context=ssl.create_default_context()) as server:
            server.login(user,password)
    except Exception as e:
        sys.exit('SMTP login failed: '+type(e).__name__)
    values=dict(KROOG_WEB_ENABLED='1',KROOG_WEB_SECRET=secrets.token_hex(32),KROOG_SMTP_HOST=host,KROOG_SMTP_USER=user,KROOG_SMTP_PASSWORD=password)
    with open(sys.argv[1],'x') as out:
        for key,value in values.items():
            value=value.replace(chr(92),chr(92)*2).replace('"',chr(92)+'"')
            print(key+'="'+value+'"',file=out)
PY
    rollback_service(){
        trap - EXIT
        rm -f "$drop" "$envfile"
        systemctl daemon-reload
        systemctl restart kroog
        echo 'Website activation reverted'
    }
    trap rollback_service EXIT
    mkdir -p "$(dirname "$drop")"
    printf '[Service]\nEnvironmentFile=%s\n' "$envfile" > "$drop"
    systemctl daemon-reload
    systemctl restart kroog
    for i in {1..60}; do
        if live 2>/dev/null && public 2>/dev/null | grep 'data-website="true"' >/dev/null && check http://127.0.0.1:3000/api/release >/dev/null; then
            trap - EXIT
            echo 'KROOG WEB OK'
            exit 0
        fi
        sleep 2
    done
    exit 1
fi
[[ ${1:-tls} == tls ]]
if [[ -e $conf || -L $conf ]]; then echo "Existing $conf left untouched"; exit 1; fi
if nginx -T 2>/dev/null | grep -E '^[[:space:]]*server_name .*kroogvinyl[.]ru' >/dev/null; then echo 'Domain already configured'; exit 1; fi
if live 2>/dev/null; then echo 'Website already running'; elif ss -ltnH 'sport = :8091' | grep . >/dev/null; then echo 'Port 8091 occupied'; exit 1; fi
install -d -m 755 "$root" "$root/.well-known" "$root/.well-known/acme-challenge"
probe=$(openssl rand -hex 16)
file=$root/.well-known/acme-challenge/$probe
printf %s "$probe" > "$file"
chmod 644 "$file"
rollback(){
    trap - EXIT
    rm -f "$file" "$conf"
    nginx -t && systemctl reload nginx
    echo 'Domain configuration reverted'
}
trap rollback EXIT
cat > "$conf" <<'NG'
server {
    listen 80;
    server_name kroogvinyl.ru www.kroogvinyl.ru;
    location ^~ /.well-known/acme-challenge/ { root /var/www/kroog-acme; }
    location / { return 308 https://kroogvinyl.ru$request_uri; }
}
NG
nginx -t && systemctl reload nginx || exit 1
sleep 2
for name in "$domain" "www.$domain"; do
    [[ $(check --resolve "$name:80:127.0.0.1" "http://$name/.well-known/acme-challenge/$probe") == "$probe" ]]
done
certbot certonly --non-interactive --webroot -w "$root" --cert-name "$domain" -d "$domain" -d "www.$domain" --keep-until-expiring --deploy-hook 'nginx -t && systemctl reload nginx'
cat >> "$conf" <<'NG'
server {
    listen 443 ssl http2;
    server_name kroogvinyl.ru www.kroogvinyl.ru;
    ssl_certificate /etc/letsencrypt/live/kroogvinyl.ru/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/kroogvinyl.ru/privkey.pem;
    if ($host = www.kroogvinyl.ru) { return 308 https://kroogvinyl.ru$request_uri; }
    location / {
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_pass http://127.0.0.1:8091;
        proxy_intercept_errors on;
        error_page 502 504 =503 @later;
    }
    location @later {
        default_type text/html;
        charset utf-8;
        add_header Cache-Control no-store always;
        return 503 '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>KROOG</title><body style="background:#fcfaf5;color:#4a1513;font:20px system-ui;padding:10vw"><h1 style="color:#fc3e09">KROOG</h1>Мастерская виниловых пластинок<p>Готовим магазин к открытию.</p></body>';
    }
}
NG
nginx -t && systemctl reload nginx || exit 1
sleep 2
for name in "$domain" "www.$domain"; do
    status=$(curl --noproxy '*' -sS --max-time 8 --resolve "$name:443:127.0.0.1" -o /dev/null -w '%{http_code}' "https://$name/")
    echo "$name HTTPS $status"
    if [[ $name == www.* ]]; then [[ $status == 308 ]]; else [[ $status == 503 || $status == 200 ]]; fi
done
check http://127.0.0.1:3000/api/release >/dev/null
rm -f "$file"
trap - EXIT
echo 'KROOG HTTPS OK'
