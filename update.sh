#!/usr/bin/env bash
# On the VM, in /opt/rag:  ./update.sh        git without sudo, docker with sudo
set -euo pipefail
cd "$(dirname "$0")"
[ -f .env ] || { echo "no .env - cp .env.example .env and fill it"; exit 1; }
git pull --ff-only
TAG="sha-$(git rev-parse HEAD | cut -c1-7)"
for i in rag-api guide-indexer; do
  sudo docker pull -q "liorgr/$i:$TAG" || { echo "liorgr/$i:$TAG is not on Docker Hub yet - look at GitHub Actions, then run again"; exit 1; }
done
if grep -q '^TAG=' .env; then sed -i "s/^TAG=.*/TAG=$TAG/" .env; else printf '\nTAG=%s\n' "$TAG" >> .env; fi
if [ "${1:-}" = "--pull-only" ]; then echo "$TAG is ready"; exit 0; fi
sudo docker compose up -d llm rerank rag-api
sudo docker compose ps
