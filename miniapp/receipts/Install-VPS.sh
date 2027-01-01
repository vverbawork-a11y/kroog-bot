#!/bin/bash
# Optional Ubuntu desktop for the dedicated receipt browser. Does not read the shop database.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
[ "$(id -u)" = 0 ] || { echo "Установка требует root на твоём сервере Ubuntu."; exit 1; }
[ -d /run/systemd/system ] || { echo "Нужен systemd."; exit 1; }
python3 -c 'import sys; assert sys.version_info >= (3,10)' || exit 1
user=kroog-checks
root=/opt/kroog-checks
home=/var/lib/kroog-checks
if id "$user" >/dev/null 2>&1 || [ -e "$root" ] || [ -e "$home" ] || [ -e /etc/systemd/system/kroog-checks.service ]; then
  echo "Установка уже существует или имя занято. Для входа запусти /opt/kroog-checks/view.sh"
  exit 1
fi
umask 022
apt-get update
apt-get install -y --no-install-recommends xvfb x11vnc xauth python3-venv fonts-dejavu-core ca-certificates
install -d -m 0755 "$root"
python3 -m venv "$root/env"
py="$root/env/bin/python"
"$py" -m pip install --disable-pip-version-check --only-binary=:all: 'playwright==1.62.0'
"$py" -m playwright install-deps chromium
useradd --system --user-group --create-home --home-dir "$home" --shell /usr/sbin/nologin "$user"
chmod 700 "$home"
install -m 0644 agent.py "$root/agent.py"
install -m 0755 desktop.sh view.sh "$root/"
install -m 0644 kroog-checks.service /etc/systemd/system/kroog-checks.service
systemctl daemon-reload
runuser -u "$user" -- env HOME="$home" "$py" -m playwright install chromium
echo "Теперь подключи программу кодом из настроек «КРУГа»."
runuser -u "$user" -- env HOME="$home" "$py" -I "$root/agent.py" --pair
systemctl enable --now kroog-checks.service
echo "Запусти VPS.command на Mac, чтобы войти в ФНС. Проверь связь в «КРУГе»."
