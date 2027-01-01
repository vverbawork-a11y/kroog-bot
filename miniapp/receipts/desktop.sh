#!/bin/bash
set -euo pipefail
umask 077
printf '%s\n%s\n' "$DISPLAY" "$XAUTHORITY" > /run/kroog-checks/session
exec /opt/kroog-checks/env/bin/python -I -u /opt/kroog-checks/agent.py
