#!/usr/bin/env bash
# Is this machine fit for the AI stack (llm + rerank + rag-api)? Changes nothing.   sudo bash check_server.sh
bad=0
t() { if [ "$2" = 1 ]; then echo "✅ $1"; else echo "❌ $1  →  $3"; bad=1; fi; }
ge() { [ "${1:-0}" -ge "$2" ] 2>/dev/null && echo 1 || echo 0; }
ok() { "$@" >/dev/null 2>&1 && echo 1 || echo 0; }

IFS=, read -r name total free drv <<<"$(nvidia-smi --query-gpu=name,memory.total,memory.free,driver_version --format=csv,noheader,nounits 2>/dev/null | head -1 | tr -d ' ')"
t "GPU: ${name:-none}, ${total:-0}MB" "$(ge "$total" 22500)" "need 24GB (L4)"
t "GPU memory free: ${free:-0}MB" "$(ge "$free" 22000)" "something holds the GPU — see nvidia-smi"
t "driver ${drv:-none}" "$(ge "${drv%%.*}" 580)" "need 580 or newer"

ram=$(free -g | awk '/^Mem/{print $2}'); t "RAM ${ram}GB" "$(ge "$ram" 30)" "need 32GB"
t "CPU $(nproc) cores" "$(ge "$(nproc)" 8)" "planned for 8"
root=$(docker info -f '{{.DockerRootDir}}' 2>/dev/null); disk=$(df -BG --output=avail "${root:-/}" | tail -1 | tr -dc 0-9)
t "disk free on ${root:-/}: ${disk}GB" "$(ge "$disk" 80)" "images + models need about 80GB"

t "docker compose" "$(ok docker compose version)" "install the compose plugin"
t "GPU inside a container" "$(ok docker run --rm --gpus all ubuntu nvidia-smi)" "NVIDIA Container Toolkit"
for p in 8080; do t "port $p free" "$([ -z "$(ss -Hltn "sport = :$p")" ] && echo 1 || echo 0)" "ss -ltnp | grep :$p"; done

for u in https://huggingface.co/BAAI/bge-m3/resolve/main/config.json \
         https://raw.githubusercontent.com/liorg/scenariobot-guide/main/index.json \
         https://api.grossman.bot/api/i18n/bundle/en; do
  t "reach ${u:8:45}" "$(ok curl -fsSL -m 15 "$u")" "blocked or down"
done
[ $bad = 0 ] && echo "== fit ==" || echo "== fix the ❌ lines first =="
