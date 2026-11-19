#!/usr/bin/env bash
# Same as automl/tools/run_tier.sh but through the local shim (automl/models_shim.yaml). Starts the shim itself
# and stops it at the end. NEW FILE; the original run_tier.sh is untouched (keep both in sync by hand).
# usage: automl/shim/run_shim_tier.sh <version> <tier> [extra swegemma args]
# env: RECOVER_LEAKS=1 (shim parses text-form tool calls; default OFF), SHIM_PORT (11500), CONCURRENCY, ONLY_IDS,
#      LOCAL_THINKING=0, SANDBOX_IMAGE, LANGFUSE_UPLOAD=1 (default here 0).
# Results: results/automl/<v>/<tier>_shim_MMDD_HHMM ; shim log copied to <run>/shim.log
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
cd "$ROOT"
V=${1:?usage: run_shim_tier.sh <version> <tier> [swegemma args]}
T=${2:?usage: run_shim_tier.sh <version> <tier> [swegemma args]}
shift 2
PY=.venv/bin/python
PORT=${SHIM_PORT:-11500}

if [ -d "automl/versions/$V/bundle" ]; then B="automl/versions/$V/bundle"
elif [ "$V" = v000 ]; then B=automl/base
else echo "no bundle for $V" >&2; exit 2; fi

IMAGE=${SANDBOX_IMAGE:-swebench-sandbox:amd64}
docker image inspect "$IMAGE" >/dev/null 2>&1 || { echo "sandbox image $IMAGE missing" >&2; exit 2; }
: "${OLLAMA_API_KEY:?OLLAMA_API_KEY is not set (it lives in ~/.zshrc)}"
docker info >/dev/null 2>&1 || { echo "Docker is not running" >&2; exit 2; }
automl/tools/check_bundle.sh "$B" >/tmp/check_bundle_shim_$$.txt 2>&1 || { cat /tmp/check_bundle_shim_$$.txt >&2; echo "check_bundle FAILED for $B" >&2; exit 2; }
rm -f /tmp/check_bundle_shim_$$.txt

case "$T" in
  smoke)
    if [ -f automl/split.json ]; then IDS=$($PY -I -c "import json;print(' '.join(json.load(open('automl/split.json'))['tiers']['smoke']))")
    else IDS="requests_7315 fastapi_14459 rich_3506"; fi ;;
  dev|dev1|dev2|check|reserve)
    [ -f automl/split.json ] || { echo "automl/split.json missing" >&2; exit 2; }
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

RUN="results/automl/$V/${T}_shim_$(date +%m%d_%H%M)"
mkdir -p "$RUN"
echo "$RUN"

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

# Start the shim (stopped by the trap). Fresh log per run.
SHIM_LOG="$RUN/shim.log"
SHIM_FLAGS="--port $PORT --log $SHIM_LOG"
[ "${LOCAL_THINKING:-1}" = 1 ] && SHIM_FLAGS="$SHIM_FLAGS --default-think"
[ "${RECOVER_LEAKS:-0}" = 1 ] && SHIM_FLAGS="$SHIM_FLAGS --recover-leaks"
if curl -s -m 2 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then echo "port $PORT already in use (stop the old shim first)" >&2; exit 2; fi
$PY -I automl/shim/shim.py $SHIM_FLAGS 2> "$RUN/shim.stderr" &
SHIM_PID=$!
trap 'kill $SHIM_PID 2>/dev/null || true' EXIT
for _ in 1 2 3 4 5 6 7 8 9 10; do curl -s -m 2 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1 && break; sleep 0.5; done
curl -s -m 2 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1 || { echo "shim did not start (see $RUN/shim.stderr)" >&2; exit 2; }

MODELS_YAML=automl/models_shim.yaml
if [ "$PORT" != 11500 ]; then
  MODELS_YAML="$RUN/models_shim.yaml"; sed "s#127.0.0.1:11500#127.0.0.1:$PORT#" automl/models_shim.yaml > "$MODELS_YAML"
fi
CMD=".venv/bin/swegemma eval --tasks data/tasks.jsonl --snapshots-dir data/snapshots --submission-dir $STAGE --results-dir $RUN --models-yaml $MODELS_YAML --sandbox docker --image $IMAGE --concurrency ${CONCURRENCY:-1} --display quiet $FLAGS $* --task-ids $IDS"
echo "$CMD" > "$RUN/command.txt"
echo "bundle=$B (staged: $STAGE) tier=$T n=$(echo $IDS | wc -w | tr -d ' ') via shim :$PORT recover_leaks=${RECOVER_LEAKS:-0} flags=[$FLAGS]" >&2
set +e
MODEL_PROXY_API_KEY=dummy bash -c "$CMD" > "$RUN/run.log" 2>&1
RC=$?
echo "swegemma exit code: $RC (log: $RUN/run.log)" >&2

if [ "$RC" -eq 0 ] && [ "${LANGFUSE_UPLOAD:-0}" = 1 ] && [ -f automl/tools/langfuse_upload.py ] && [ -f "$RUN/task_results.jsonl" ]; then
  $PY -I automl/tools/langfuse_upload.py "$RUN" --version "$V" --tier "$T" >&2 || echo "langfuse upload failed (ignored)" >&2
fi
exit $RC
