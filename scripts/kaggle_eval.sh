#!/usr/bin/env bash
# Evaluate a fixed agent bundle on our local tasks on a Kaggle GPU (REAL competition model on vLLM), grade with hidden tests.
# No competition submission. Eval only.
# Usage: scripts/kaggle_eval.sh BUNDLE_DIR MODEL [SPLITS]      MODEL = 31b | e4b, SPLITS = train,val (default)
#        scripts/kaggle_eval.sh gold [SPLITS]                   grade the GOLD patches (no model, CPU kernel): which tasks are gradeable?
#        Tasks listed nowhere in research/autoprompt/gradeable.txt are skipped when that file exists (ALL_TASKS=1 = no filter)
#        ONLY=id1,id2 scripts/kaggle_eval.sh ...               smoke test: just these tasks
#        PAR=6 (default; gold 4)                                tasks run concurrently against the one vLLM server
#        scripts/kaggle_eval.sh fetch MODEL BUNDLE_NAME_OR_DIR  download latest kernel output + print the table
# Kernel slug = gemma4-eval-<model>-<bundle name, sanitized> (one kernel per model+bundle, so parallel bundles don't overwrite)
# Bundle: prompts/system.md, eval_config.yaml (evaluation:), configs/sampling.yaml (+ agent.yaml: no run_skill_script = skills hidden)
# Needs: ~/.kaggle/access_token. Results: results/kaggle_eval/<model>_<bundle>_<timestamp>/
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
USER_NAME="${KAGGLE_USER:-$(kaggle config view | awk '/username:/ {print $3}')}"

slug() {  # slug MODEL BUNDLE_NAME -> gemma4-eval-<model>-<bundle>, [a-z0-9-], max 50 chars
  local b; b="$(printf '%s' "$2" | tr 'A-Z_' 'a-z-' | tr -c 'a-z0-9\n-' '-')"
  printf '%s' "gemma4-eval-$1-$b" | cut -c1-50 | sed 's/-*$//'
}

fetch() {  # fetch KERNEL OUT
  mkdir -p "$2"
  kaggle kernels output "$1" -p "$2" >/dev/null
  echo "results: $2"
  if [ -f "$2/results.jsonl" ]; then python3 "$ROOT/scripts/kaggle_eval_table.py" "$2/results.jsonl" ${GRADEABLE_OUT:+--write-gradeable "$GRADEABLE_OUT"}
  else echo "no results.jsonl yet (see the *.log in $2)"; fi
}

if [ "${1:-}" = fetch ]; then
  M="${2:?model 31b|e4b}"
  B="$(basename "${3:?bundle name}")"
  fetch "$USER_NAME/$(slug "$M" "$B")" "$ROOT/results/kaggle_eval/${M}_${B}_$(date +%Y%m%d_%H%M%S)"
  exit 0
fi

if [ "${1:-}" = gold ]; then BUNDLE=gold; MODEL=gold; SPLITS="${2:-train,val}"
else
  BUNDLE="$(cd "${1:?bundle dir}" && pwd)"
  MODEL="${2:?model: 31b or e4b}"
  SPLITS="${3:-train,val}"
fi
GPU=true
case "$MODEL" in
  gold) MODEL_SRC=""; GPU=false ;;
  31b) MODEL_SRC="google/gemma-4/Other/gemma-4-31b-it-qat-w4a16-ct/2" ;;
  e4b) MODEL_SRC="google/gemma-4/Other/gemma-4-e4b-it-qat-w4a16-ct/2" ;;
  *) echo "model must be 31b, e4b or: gold" >&2; exit 1 ;;
esac
NAME="$(basename "$BUNDLE")"
SLUG="$(slug "$MODEL" "$NAME")"
KERNEL="$USER_NAME/$SLUG"
BUILD="$ROOT/build/kaggle/$SLUG"
OUT="$ROOT/results/kaggle_eval/${MODEL}_${NAME}_$(date +%Y%m%d_%H%M%S)"

# 1. Constants block: bundle env (budgets/sampling), task list, bundle prompt, embedded loop modules + 03-fast-loop.py
rm -rf "$BUILD" && mkdir -p "$BUILD"
"$ROOT/.venv/bin/python" - "$ROOT" "$BUNDLE" "$SPLITS" "${ONLY:-}" "$MODEL" > "$BUILD/eval.py" <<'PY'
import base64, json, os, pathlib, sys
import yaml
root, bundle, splits, only, model = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5]
b64 = lambda b: base64.b64encode(b).decode()
gold = model == "gold"
if gold:
    env, prompt = {"GOLD": "1"}, b"gold"
else:
    ev = yaml.safe_load((bundle / "eval_config.yaml").read_text())["evaluation"]
    flow = "SequentialAgent" in (bundle / "agent.yaml").read_text()          # aider-style flow: sub_agents/ + editor prompt
    sm = yaml.safe_load(next(bundle.glob("*/sampling.yaml")).read_text())
    env = {"MAX_TOOL_CALLS": ev["max_tool_calls"], "MAX_TIME_MIN": ev["max_time_minutes"], "MAX_TURNS": ev["max_turns"],
           "CMD_TIMEOUT": ev["timeout_seconds"], "MAX_TOKENS": sm["max_output_tokens"],
           "TEMPERATURE": sm["temperature"], "TOP_P": sm["top_p"]}
    agent = bundle / "agent.yaml"
    if not agent.exists() or "run_skill_script" not in agent.read_text():
        env["NO_SKILL_TOOL"] = "1"                    # bundle has no skills: hide run_skill_script
    prompt = ((bundle / "sub_agents/harness_rules.md") if flow else (bundle / "prompts/system.md")).read_bytes()
env = {k: str(v) for k, v in env.items()}
bundle_files = {}
if not gold and flow:
    bundle_files = {str(f.relative_to(bundle)): b64(f.read_bytes()) for f in bundle.rglob("*") if f.is_file() and f.suffix in (".yaml", ".md")}
tasks = [[json.loads(ln)["instance_id"], s] for s in splits.split(",")
         for ln in (root / "research/nav/data" / f"{s}.jsonl").read_text().splitlines() if ln.strip()]
ok = root / "research/autoprompt/gradeable.txt"
if ok.exists() and not gold and not os.environ.get("ALL_TASKS"):
    keep = {ln.split()[0] for ln in ok.read_text().splitlines() if ln.strip() and not ln.startswith("#")}
    print(f"gradeable.txt: skipping {sum(t[0] not in keep for t in tasks)} ungradeable tasks", file=sys.stderr)
    tasks = [t for t in tasks if t[0] in keep]
if only:
    tasks = [t for t in tasks if t[0] in only.split(",")]
    assert tasks, f"ONLY={only} matches no task in {splits}"
src = root / "src/gemma_agent"
mods = {f"gemma_agent.{n}": b64((src / f"{n}.py").read_bytes()) for n in ("loop_config", "loop_tracing")}
print("# ───── constants embedded by scripts/kaggle_eval.sh (bundle, task ids, loop modules) ─────")
print(f"BUNDLE_FILES_B64 = {bundle_files!r}")
print(f"EVAL_ENV = {env!r}\nTASKS = {tasks!r}\nPROMPT_B64 = {b64(prompt)!r}")
print(f"MODS_B64 = {mods!r}\nFAST_LOOP_B64 = {b64((root / 'notebooks/03-fast-loop.py').read_bytes())!r}")
print(f"WORKER_B64 = {b64((root / 'scripts/kaggle_eval_worker.py').read_bytes())!r}\nPAR = {int(os.environ.get('PAR') or (4 if gold else 6))}")
PY
{ sed "s/__MODEL_KEY__/$MODEL/" "$ROOT/scripts/kaggle_eval_header.py"; cat "$BUILD/eval.py" "$ROOT/scripts/kaggle_eval_driver.py"; } > "$BUILD/eval_run.py"
rm "$BUILD/eval.py"
python3 -c "import ast,sys; ast.parse(open('$BUILD/eval_run.py').read())"

MACHINE=""; [ "$GPU" = true ] && MACHINE=$',\n  "machine_shape": "NvidiaL4"'
cat > "$BUILD/kernel-metadata.json" <<EOF2
{
  "id": "$KERNEL",
  "title": "$SLUG",
  "code_file": "eval_run.py",
  "language": "python",
  "kernel_type": "script",
  "is_private": true,
  "enable_gpu": $GPU,
  "enable_internet": false,
  "competition_sources": ["gemma-4-developer-agent"],
  "dataset_sources": ["metric/gemma-4-developer-agent-wheelhouse", "$USER_NAME/gemma4-eval-testwheels"],
  "model_sources": [$([ -n "$MODEL_SRC" ] && echo "\"$MODEL_SRC\"")],
  "kernel_sources": [],
  "docker_image": "gcr.io/kaggle-private-byod/python@sha256:37c64f7dd9c54116ecd1bcc88817c5469b88387388fade02bfa8bf3fc647d461"$MACHINE
}
EOF2

# 2. Push (starts a new run)
echo "pushing $KERNEL (bundle $NAME, splits $SPLITS${ONLY:+, only $ONLY})..."
PUSH="$(kaggle kernels push -p "$BUILD" 2>&1)"; echo "$PUSH"
case "$PUSH" in *[Ee]rror*) echo "push failed" >&2; exit 1 ;; esac

# 3. Wait until it finishes (full run: hours)
[ "${NOWAIT:-}" = 1 ] && { echo "pushed; fetch later: scripts/kaggle_eval.sh fetch $MODEL $NAME"; exit 0; }
while :; do
  status="$(kaggle kernels status "$KERNEL" 2>&1 | tail -1)"
  echo "$(date +%H:%M:%S) $status"
  case "$status" in
    *[Cc]omplete*|*COMPLETE*|*[Ee]rror*|*ERROR*|*[Cc]ancel*|*CANCEL*) break ;;
  esac
  sleep 120
done

# 4. Download + table
fetch "$KERNEL" "$OUT"
