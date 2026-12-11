#!/bin/bash
# NEXUS local engine — 16GB (qwen3:14b) / 30GB host. One model loaded at a time.
set -e
export OLLAMA_HOST="${OLLAMA_HOST:-0.0.0.0:11434}"   # LAN only; do NOT expose to internet
export OLLAMA_MAX_LOADED_MODELS=1
export OLLAMA_NUM_PARALLEL=1
export OLLAMA_CONTEXT_LENGTH="${OLLAMA_CONTEXT_LENGTH:-8192}"
export OLLAMA_KEEP_ALIVE="${OLLAMA_KEEP_ALIVE:-30m}"
if [ "${NEXUS_PROFILE:-}" = 16gb ]; then DEFAULT_MODEL=qwen3:14b; else DEFAULT_MODEL=qwen3:32b; fi
MODEL="${NEXUS_MODEL:-$DEFAULT_MODEL}"   # 16gb: qwen3:14b Q4_K_M; 30gb alt: qwen3:30b-a3b
command -v ollama >/dev/null || { echo "Install: curl -fsSL https://ollama.com/install.sh | sh"; exit 1; }
ollama serve &
SRV=$!; trap 'kill $SRV' EXIT INT TERM
for i in $(seq 1 30); do curl -sf http://127.0.0.1:11434/api/version >/dev/null && break; sleep 1; done
ollama pull "$MODEL"
echo "Ready: http://<host-ip>:11434/v1  model=$MODEL"
echo "Verify: curl http://127.0.0.1:11434/v1/models"
wait $SRV
