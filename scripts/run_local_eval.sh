#!/usr/bin/env bash
# Run local eval on one task (default fastapi_15661) against the llama.cpp server.
# Usage: scripts/run_local_eval.sh [task_id] [run_name]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TASK="${1:-fastapi_15661}"
RUN="${2:-$(date +%Y%m%d_%H%M%S)}"
URL="http://127.0.0.1:${LLAMA_PORT:-8080}/v1/models"

"$ROOT/scripts/check_submission.sh"
[ -n "${MODELS_YAML:-}" ] || curl -sf -m 5 "$URL" >/dev/null || { echo "FAIL: llama.cpp not up at $URL (run scripts/serve_llama.sh)"; exit 1; }
docker info >/dev/null 2>&1 || { echo "FAIL: Docker not running"; exit 1; }
docker image inspect swebench-sandbox:latest >/dev/null 2>&1 \
  || { echo "FAIL: build image: docker build -t swebench-sandbox:latest -f data/docker/Dockerfile.sandbox data/docker"; exit 1; }

# Stage a clean copy: harness rejects .gitkeep/.DS_Store (build_submission.sh strips them too).
STAGE="$(mktemp -d)"; trap 'rm -rf "$STAGE"' EXIT
rsync -a --exclude '.gitkeep' --exclude '.DS_Store' "$ROOT/submission/" "$STAGE/"

# Expand ${VAR} placeholders (API keys) into a temp models file; never written into the repo.
MODELS="${MODELS_YAML:-$ROOT/configs/local_models.yaml}"
envsubst < "$MODELS" > "$STAGE.models.yaml"; trap 'rm -rf "$STAGE" "$STAGE.models.yaml"' EXIT

"$ROOT/.venv/bin/swegemma" eval \
  --tasks "$ROOT/data/tasks.jsonl" \
  --snapshots-dir "$ROOT/data/snapshots" \
  --submission-dir "$STAGE" \
  --results-dir "$ROOT/results/${TASK}/${RUN}" \
  --models-yaml "$STAGE.models.yaml" \
  --sandbox docker \
  --task-id "$TASK"
