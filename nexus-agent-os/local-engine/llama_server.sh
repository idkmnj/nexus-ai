#!/bin/bash
# llama-server GGUF alternative, OpenAI-compatible. 30GB RAM: Q4_K_M 32B ~20GB, ctx 8192.
set -e
GGUF="${1:?Usage: ./llama_server.sh /path/model-Q4_K_M.gguf}"
exec llama-server -m "$GGUF" --host 0.0.0.0 --port 8081 \
  --ctx-size "${CTX:-8192}" --temp "${TEMP:-0.7}" \
  -ngl "${NGL:-99}" --threads "${THREADS:-$(nproc)}" --alias "${ALIAS:-qwen3:32b}"
# App Base URL: http://<host-ip>:8081/v1
