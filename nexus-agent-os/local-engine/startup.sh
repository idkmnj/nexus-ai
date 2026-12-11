#!/bin/bash
# NEXUS engine startup — 16GB profile (qwen3:14b Q4_K_M, Colab T4) or
# 30GB host/Kaggle (30b-a3b+32b). Installs Ollama if missing, serves in
# background, pulls profile models, verifies with ollama list.
# One model loaded at a time (OLLAMA_MAX_LOADED_MODELS=1) for OS/watchdog headroom.
set -euo pipefail
export OLLAMA_HOST="${OLLAMA_HOST:-0.0.0.0:11434}"   # LAN/tunnel only; never expose raw to internet
export OLLAMA_MAX_LOADED_MODELS=1
export OLLAMA_NUM_PARALLEL=1
export OLLAMA_CONTEXT_LENGTH="${OLLAMA_CONTEXT_LENGTH:-8192}"
export OLLAMA_KEEP_ALIVE="${OLLAMA_KEEP_ALIVE:-30m}"
# Profile: NEXUS_PROFILE=16gb|30gb; auto = 16gb when total RAM < 24GB.
PROFILE="${NEXUS_PROFILE:-auto}"
if [ "$PROFILE" = auto ]; then
  RAM_KB=$(awk '/MemTotal/{print $2}' /proc/meminfo 2>/dev/null || echo 0)
  if [ "${RAM_KB:-0}" -gt 0 ] && [ "$RAM_KB" -lt 25165824 ]; then PROFILE=16gb; else PROFILE=30gb; fi
fi
if [ "$PROFILE" = 16gb ]; then
  MODELS=("qwen3:14b")   # Q4_K_M ~9GB: fits 16GB RAM / Colab T4 15GB VRAM
else
  MODELS=("qwen3:30b-a3b" "qwen3:32b")   # faster MoE first, dense second
fi
echo "[startup] profile=$PROFILE models=${MODELS[*]} ctx=$OLLAMA_CONTEXT_LENGTH max_loaded=1"

if ! command -v ollama >/dev/null 2>&1; then
  echo "[startup] installing Ollama..."
  curl -fsSL https://ollama.com/install.sh | sh
fi

if ! curl -sf -m 3 http://127.0.0.1:11434/api/version >/dev/null 2>&1; then
  echo "[startup] starting ollama serve (background)..."
  nohup ollama serve >>/tmp/nexus-ollama.log 2>&1 &
  echo $! > /tmp/nexus-ollama.pid
fi
for i in $(seq 1 60); do
  curl -sf -m 3 http://127.0.0.1:11434/api/version >/dev/null 2>&1 && break
  [ "$i" = 60 ] && { echo "[startup] ERROR: ollama did not come up; see /tmp/nexus-ollama.log"; exit 1; }
  sleep 1
done

for m in "${MODELS[@]}"; do
  echo "[startup] pulling $m ..."
  ollama pull "$m"
done

echo "[startup] ollama list:"
ollama list
for m in "${MODELS[@]}"; do
  ollama list | grep -q "^${m%%:*}:${m##*:}" || { echo "[startup] ERROR: $m missing from ollama list"; exit 1; }
done
echo "[startup] ready: Base URL http://<host-ip>:11434/v1  models=${MODELS[*]}"
echo "[startup] verify: curl http://127.0.0.1:11434/v1/models"
