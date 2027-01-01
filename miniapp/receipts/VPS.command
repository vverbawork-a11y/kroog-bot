#!/bin/bash
set -euo pipefail
echo "Для уже установленного сервера. Сверь адрес со своим VPS."
read -r -p "Имя или IPv4 сервера без root@ > " server
[[ "$server" =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]*$ ]] || exit 1
exec /usr/bin/ssh -t -o ExitOnForwardFailure=yes -L 127.0.0.1:5928:/run/kroog-checks/monitor.sock "root@$server" /opt/kroog-checks/view.sh
