#!/usr/bin/env bash
# On the VM, in ~/rag-api:  bash update.sh        git without sudo, docker with sudo
# Takes the latest images from Docker Hub. Back to an older one: TAG=sha-... in .env, then sudo docker compose up -d rag-api
set -euo pipefail
cd "$(dirname "$0")"
git pull --ff-only
sed -i '/^TAG=/d' .env
sudo docker compose pull rag-api indexer
sudo docker compose up -d llm rerank rag-api
sudo docker compose ps
