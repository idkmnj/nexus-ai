#!/bin/bash
# Restart engine if /api/version dies; leave RAM headroom check.
while true; do
  curl -sf -m 5 http://127.0.0.1:11434/api/version >/dev/null || { echo "$(date) engine down, restarting"; pkill -f "ollama serve" 2>/dev/null; sleep 2; nohup "$(dirname "$0")/ollama_serve.sh" >>/tmp/nexus-engine.log 2>&1 & }
  sleep 30
done
