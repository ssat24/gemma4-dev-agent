#!/usr/bin/env bash
# Run one version on one tier with swegemma (serial, Docker sandbox, Ollama Cloud 31B).
# usage: automl/tools/run_tier.sh <version> <tier> [extra swegemma args]
#   version : v000 (automl/base unless automl/versions/v000/bundle exists) or vNNN
#   tier    : smoke | dev1 | dev2 | dev | check | reserve | all   (dev1 = easy dev tasks, dev2 = easy+medium)
#   ONLY_IDS="id1 id2"  re-run just these tasks (the tier name is then only a label)
# Backend traps, all handled here (learned 2026-11-09):
#   1. swegemma does NOT read eval_config.yaml           -> budgets are passed as flags.
#   2. swegemma does NOT expand ${VARS} in models.yaml    -> key goes in MODEL_PROXY_API_KEY.
#   3. the arm64 sandbox image cannot import pydantic_core -> use swebench-sandbox:amd64.
#   4. Ollama Cloud runs WITHOUT thinking unless the request carries reasoning_effort (the harness sends it
#      only when thinking_level is set). Without it the model often returns an empty answer (0 tool calls).
#      Kaggle's vLLM thinks via thinking_budget. So the run uses a STAGED COPY of the bundle in which a
#      thinking_level (LOW/MEDIUM/HIGH from thinking_budget) is added. The saved bundle is never changed.
#      LOCAL_THINKING=0 turns this off.
# Prints the results dir on the first line. Everything swegemma prints goes to <results dir>/run.log.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
cd "$ROOT"
V=${1:?usage: run_tier.sh <version> <tier> [swegemma args]}
T=${2:?usage: run_tier.sh <version> <tier> [swegemma args]}
shift 2
PY=.venv/bin/python

if [ -d "automl/versions/$V/bundle" ]; then B="automl/versions/$V/bundle"
elif [ "$V" = v000 ]; then B=automl/base
else echo "no bundle for $V" >&2; exit 2; fi

# Sandbox image. Kaggle runs x86_64; the data/wheels pydantic_core wheel is x86-only. Build once:
#   docker build --platform linux/amd64 -t swebench-sandbox:amd64 -f data/docker/Dockerfile.sandbox data/docker
IMAGE=${SANDBOX_IMAGE:-swebench-sandbox:amd64}
docker image inspect "$IMAGE" >/dev/null 2>&1 || { echo "sandbox image $IMAGE missing (see the build line in this script)" >&2; exit 2; }

# Dev backend: default Ollama Cloud. DEV_BACKEND=gemini -> Gemini API (automl/models_gemini.yaml, GEMINI_API_KEY).
if [ "${DEV_BACKEND:-ollama}" = gemini ]; then
  : "${GEMINI_API_KEY:?GEMINI_API_KEY is not set (it lives in ~/.zshrc)}"
  MODELS_YAML=automl/models_gemini.yaml; BACKEND_KEY="$GEMINI_API_KEY"
else
  : "${OLLAMA_API_KEY:?OLLAMA_API_KEY is not set (it lives in ~/.zshrc)}"
  MODELS_YAML=automl/models.yaml; BACKEND_KEY="$OLLAMA_API_KEY"
fi
docker info >/dev/null 2>&1 || { echo "Docker is not running" >&2; exit 2; }
automl/tools/check_bundle.sh "$B" >/tmp/check_bundle_$$.txt 2>&1 || { cat /tmp/check_bundle_$$.txt >&2; echo "check_bundle FAILED for $B" >&2; exit 2; }
rm -f /tmp/check_bundle_$$.txt

case "$T" in
  smoke)
    if [ -f automl/split.json ]; then IDS=$($PY -I -c "import json;print(' '.join(json.load(open('automl/split.json'))['tiers']['smoke']))")
    else IDS="requests_7315 fastapi_14459 rich_3506"; fi ;;
  dev|dev1|dev2|check|reserve)
    # dev1 = easy dev tasks, dev2 = easy + medium dev tasks, dev = all 24 (curriculum stages, see program.md)
    [ -f automl/split.json ] || { echo "automl/split.json missing (run make_split.py, human approves)" >&2; exit 2; }
    IDS=$($PY -I -c "
import json, csv
tier = '$T'
base = 'dev' if tier in ('dev1', 'dev2') else tier
ids = json.load(open('automl/split.json'))['tiers'][base]
if tier in ('dev1', 'dev2'):
    diff = {r['task']: r['difficulty'] for r in csv.DictReader(open('automl/task_classes.csv'))}
    keep = {'easy'} if tier == 'dev1' else {'easy', 'medium'}
    ids = [i for i in ids if diff.get(i) in keep]
print(' '.join(ids))
") ;;
  all)
    IDS=$($PY -I -c "import json;print(' '.join(json.loads(l)['instance_id'] for l in open('data/tasks.jsonl')))") ;;
  *) echo "tier must be smoke|dev1|dev2|dev|check|reserve|all" >&2; exit 2 ;;
esac
if [ -n "${ONLY_IDS:-}" ]; then IDS="$ONLY_IDS"; fi

FLAGS=$($PY -I -c "
import yaml
e = yaml.safe_load(open('$B/eval_config.yaml'))['evaluation']
print(f\"--timeout-seconds {e['timeout_seconds']} --max-tool-calls {e['max_tool_calls']} --max-turns {e['max_turns']} --max-time-minutes {e['max_time_minutes']}\")
")

RUN="results/automl/$V/${T}_$(date +%m%d_%H%M)"
mkdir -p "$RUN"
echo "$RUN"

# Staged copy of the bundle for this run (see trap 4). The saved bundle stays Kaggle-faithful.
STAGE="$RUN/bundle_local"
rsync -a --exclude '.DS_Store' "$B/" "$STAGE/"
if [ "${LOCAL_THINKING:-1}" = 1 ]; then
  $PY -I - "$STAGE" >&2 <<'PYEOF'
import re, sys, pathlib
root = pathlib.Path(sys.argv[1])
n = 0
def rep(m):
    global n
    ind, val = m.group(1), int(m.group(2))
    if val <= 0:
        return m.group(0)
    lvl = 'LOW' if val <= 2048 else ('MEDIUM' if val <= 8192 else 'HIGH')
    n += 1
    return m.group(0) + '\n' + ind + 'thinking_level: ' + lvl
for p in list(root.rglob('*.yaml')) + list(root.rglob('*.yml')):
    txt = p.read_text()
    if 'thinking_budget' not in txt or 'thinking_level' in txt:
        continue
    new = re.sub(r'^([ \t]*)thinking_budget:[ \t]*(\d+)[ \t]*$', rep, txt, flags=re.M)
    if new != txt:
        p.write_text(new)
print('local thinking adapter: added thinking_level to', n, 'thinking_budget line(s)')
PYEOF
fi

CMD=".venv/bin/swegemma eval --tasks data/tasks.jsonl --snapshots-dir data/snapshots --submission-dir $STAGE --results-dir $RUN --models-yaml $MODELS_YAML --sandbox docker --image $IMAGE --concurrency ${CONCURRENCY:-1} --display quiet $FLAGS $* --task-ids $IDS"
echo "$CMD" > "$RUN/command.txt"
echo "bundle=$B (staged: $STAGE) tier=$T n=$(echo $IDS | wc -w | tr -d ' ') flags=[$FLAGS]" >&2
set +e
MODEL_PROXY_API_KEY="$BACKEND_KEY" bash -c "$CMD" > "$RUN/run.log" 2>&1
RC=$?
echo "swegemma exit code: $RC (log: $RUN/run.log)" >&2

# Observability: send every finished tier run to Langfuse (traces + resolved / failure_tag scores).
# Skipped without keys in .env; set LANGFUSE_UPLOAD=0 to skip. An upload problem never fails the run.
if [ "$RC" -eq 0 ] && [ "${LANGFUSE_UPLOAD:-1}" = 1 ] && [ -f automl/tools/langfuse_upload.py ] && [ -f "$RUN/task_results.jsonl" ]; then
  $PY -I automl/tools/langfuse_upload.py "$RUN" --version "$V" --tier "$T" >&2 \
    || echo "langfuse upload failed (ignored, run is fine)" >&2
fi
exit $RC
