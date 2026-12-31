#!/usr/bin/env bash
# On the VM, once:  sudo bash deploy/nightly.sh            index the guide every night at 03:00, Israel time
#                   sudo bash deploy/nightly.sh remove     stop doing it
# A night when the machine was off is made up for when it starts.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
DIR=$(cd "$(dirname "$0")/.." && pwd)
U=${UNIT_DIR:-/etc/systemd/system}

if [ "${1:-}" = remove ]; then
  systemctl disable --now guide-indexer.timer
  rm -f "$U"/guide-indexer.{service,timer}; systemctl daemon-reload; echo "removed"; exit 0
fi

cat > "$U/guide-indexer.service" <<EOF
[Unit]
Description=Index the ScenarioBot guide
Wants=network-online.target
After=network-online.target docker.service

[Service]
Type=oneshot
Environment=HOME=/root
ExecStart=/bin/bash "$DIR/index.sh"
TimeoutStartSec=2h
EOF
cat > "$U/guide-indexer.timer" <<EOF
[Unit]
Description=Index the ScenarioBot guide every night

[Timer]
OnCalendar=*-*-* 03:00:00 Asia/Jerusalem
Persistent=true

[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable --now guide-indexer.timer
systemctl list-timers guide-indexer.timer --no-pager
