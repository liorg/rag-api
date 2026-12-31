#!/usr/bin/env bash
# On the VM:  bash index.sh              index what changed in the public guide, then check that rag-api loaded it
#             bash index.sh --dry-run    only show what would change
#             bash index.sh --full       rebuild everything
# The nightly job (deploy/nightly.sh) runs this same file.
set -euo pipefail
cd "$(dirname "$0")"
SUDO=sudo; [ "$(id -u)" = 0 ] && SUDO=

out=$(mktemp); trap 'rm -f "$out"' EXIT
$SUDO docker compose run --rm -T indexer --git "$@" 2>&1 | tee "$out"
case " $* " in *" --dry-run "*) exit 0;; esac

commit=$(sed -n 's/^commit \([0-9a-f]\{7,\}\) .*/\1/p' "$out" | tail -1)
[ -n "$commit" ] || { echo "FAIL: the indexer printed no commit"; exit 1; }
for _ in $(seq 18); do                      # rag-api looks for a new run every 60 seconds
  health=$(curl -s --max-time 10 localhost:8080/health || true)
  case "$health" in *"\"guide_commit\":\"$commit"*) echo "OK: rag-api answers from $commit"; exit 0;; esac
  sleep 10
done
echo "FAIL: indexed $commit, but rag-api did not load it. /health: ${health:-no answer}"
exit 1
