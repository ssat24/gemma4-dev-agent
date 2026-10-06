#!/usr/bin/env bash
# Serve Gemma 4 31B GGUF with llama.cpp, close to competition vLLM settings
# (32k context, jinja chat template for tool calls). Override with env vars.
set -euo pipefail
MODEL="${GEMMA_GGUF:-$HOME/models/gemma4/gemma-4-31B-it-Q4_K_S.gguf}"
PORT="${LLAMA_PORT:-8080}"
CTX="${LLAMA_CTX:-32768}"
exec llama-server \
  -m "$MODEL" \
  --alias gemma-4-31b-it \
  --host 127.0.0.1 --port "$PORT" \
  -c "$CTX" \
  --jinja \
  -ngl 999 \
  --flash-attn on \
  -ctk q8_0 -ctv q8_0
