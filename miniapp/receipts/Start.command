#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
if [ "$(id -u)" -eq 0 ]; then echo "Запусти от своего обычного пользователя."; exit 1; fi
root="$HOME/.kroog-receipts"
mkdir -p "$root"
chmod 700 "$root"
if [ "$(uname -s)" = Darwin ] && [ ! -d "/Applications/Google Chrome.app" ]; then
  echo "Нужен Google Chrome в папке Программы."
  exit 1
fi
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3,10))' 2>/dev/null; then
  echo "Установи Python 3.12 или 3.13 с https://www.python.org/downloads/macos/ и снова запусти Start.command."
  exit 1
fi
py="$root/env/bin/python"
if [ ! -x "$py" ]; then python3 -m venv "$root/env"; fi
if ! "$py" -c 'import importlib.metadata as m; import certifi; assert m.version("playwright")=="1.62.0"' 2>/dev/null; then
  "$py" -m pip install --disable-pip-version-check --only-binary=:all: 'playwright==1.62.0' certifi
fi
if [ "$(uname -s)" = Darwin ]; then
  export SSL_CERT_FILE="$("$py" -m certifi)"
  exec /usr/bin/caffeinate -i "$py" -I -u agent.py "$@"
else
  "$py" -m playwright install chromium
  exec "$py" -I -u agent.py "$@"
fi
