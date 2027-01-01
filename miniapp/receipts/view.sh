#!/bin/bash
set -euo pipefail
if [ "$(id -u)" = 0 ]; then
  exec runuser -u kroog-checks -- env HOME=/var/lib/kroog-checks /opt/kroog-checks/view.sh
fi
[ "$(id -un)" = kroog-checks ] || exit 1
umask 077
dir=/run/kroog-checks
if [ ! -s "$dir/session" ]; then echo "Проверь systemctl status kroog-checks"; exit 1; fi
exec 9>"$dir/view.lock"
flock -n 9 || { echo "Окно входа уже открыто."; exit 1; }
{ read -r DISPLAY; read -r XAUTHORITY; } < "$dir/session"
export DISPLAY XAUTHORITY
trap 'rm -f "$dir/monitor.sock" "$dir/vnc-pass"' EXIT
rm -f "$dir/monitor.sock" "$dir/vnc-pass"
echo "Придумай разовый пароль просмотра из 8 латинских букв и цифр. Не используй пароль ФНС."
x11vnc -storepasswd "$dir/vnc-pass"
echo "Открой на Mac vnc://127.0.0.1:5928 в Finder через Cmd + K. Окно закроется через 10 минут."
timeout 600 x11vnc -norc -display "$DISPLAY" -auth "$XAUTHORITY" -rfbauth "$dir/vnc-pass" -rfbport 0 -no6 -unixsock "$dir/monitor.sock" -once -nosel -noremote -quiet
