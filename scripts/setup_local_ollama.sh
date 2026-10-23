#!/usr/bin/env bash
# Local small model for the fast loop (BACKEND=local): gemma4:e4b with 32k context (= competition max_model_len).
# Ollama's OpenAI endpoint ignores num_ctx per request, so bake it into a derived model. Idempotent.
set -euo pipefail
BASE=${1:-gemma4:e4b}; NAME=${2:-gemma4-e4b-32k}
ollama show "$BASE" >/dev/null 2>&1 || ollama pull "$BASE"
MF=$(mktemp); trap 'rm -f "$MF"' EXIT
printf 'FROM %s\nPARAMETER num_ctx 32768\n' "$BASE" > "$MF"
ollama create "$NAME" -f "$MF"
ollama show "$NAME" --parameters
