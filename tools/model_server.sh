#!/bin/bash
# Keeps the local Qwen3-1.7B llama.cpp server on :8083 alive (restarts it if something kills it).
: "${MODEL_FILE:?set MODEL_FILE to the local GGUF model file}"
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LOG_FILE="${MODEL_SERVER_LOG:-$REPO_DIR/results/model_server.log}"
cd "${LLAMA_DIR:?set LLAMA_DIR to your llama.cpp build directory}"
while true; do
  if ! curl -s --max-time 5 127.0.0.1:8083/health | grep -q ok; then
    if ! pgrep -f "port 8083" >/dev/null; then
      echo "$(date -Is) starting server" >> "$REPO_DIR/results/model_server_restarts.log"
      nohup ./llama-server -m "$MODEL_FILE" --port 8083 -c 16384 -t 3 --parallel 2 \
        --cache-type-k q8_0 --cache-type-v q8_0 -fa on --jinja >> "$LOG_FILE" 2>&1 &
    fi
  fi
  sleep 10
done
