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

# Save a run record + the exact submission used (no secrets), so results/<task>/<run>/ is self-explanatory.
RESDIR="$ROOT/results/${TASK}/${RUN}"; mkdir -p "$RESDIR"
rsync -a "$STAGE/" "$RESDIR/submission/"
TASK="$TASK" RUN="$RUN" ROOT="$ROOT" MODELS_SRC="${MODELS_YAML:-$ROOT/configs/local_models.yaml}" python3 -I - <<'PY'
import json, os, subprocess, datetime
r = os.environ["ROOT"]
git = lambda *a: subprocess.run(["git", "-C", r, *a], capture_output=True, text=True).stdout.strip()
models = [l for l in open(os.environ["MODELS_SRC"]).read().splitlines() if "api_key" not in l]
json.dump({"task": os.environ["TASK"], "run": os.environ["RUN"],
           "started": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
           "git_commit": git("rev-parse", "--short", "HEAD"), "git_branch": git("branch", "--show-current"),
           "git_dirty_files": git("status", "--short", "--", "submission").splitlines(),
           "models_yaml": os.path.basename(os.environ["MODELS_SRC"]), "models_yaml_text": "\n".join(models)},
          open(os.path.join(r, "results", os.environ["TASK"], os.environ["RUN"], "run_meta.json"), "w"), indent=1)
PY

# LLM_LOG=1 (default): route model calls through a logging proxy -> results/<task>/<run>/llm_calls.jsonl
if [ "${LLM_LOG:-1}" = "1" ]; then
  UPSTREAM="$(awk '/api_base:/ {print $2; exit}' "$STAGE.models.yaml")"
  PPORT="${LLM_LOG_PORT:-8099}"; mkdir -p "$RESDIR"
  python3 -I "$ROOT/scripts/llm_log_proxy.py" --port "$PPORT" --upstream "$UPSTREAM" --out "$RESDIR/llm_calls.jsonl" &
  PROXY_PID=$!; trap 'kill $PROXY_PID 2>/dev/null; rm -rf "$STAGE" "$STAGE.models.yaml"' EXIT
  sed -i '' "s#api_base: .*#api_base: http://127.0.0.1:$PPORT/v1#" "$STAGE.models.yaml"; sleep 1
fi

"$ROOT/.venv/bin/swegemma" eval \
  --tasks "$ROOT/data/tasks.jsonl" \
  --snapshots-dir "$ROOT/data/snapshots" \
  --submission-dir "$STAGE" \
  --results-dir "$RESDIR" \
  --models-yaml "$STAGE.models.yaml" \
  --sandbox docker \
  --task-id "$TASK"
