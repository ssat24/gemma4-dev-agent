#!/usr/bin/env bash
# Run notebooks/03-fast-loop.py on a Kaggle GPU (competition model on vLLM), then download results.
# Usage: scripts/kaggle_fast_loop.sh [task_id]
# Needs: ~/.kaggle/access_token. Results: results/kaggle/<task>/<timestamp>/
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TASK="${1:-fastapi_14786}"
USER_NAME="${KAGGLE_USER:-$(kaggle config view | awk '/username:/ {print $3}')}"
SLUG="gemma4-fast-loop"
KERNEL="$USER_NAME/$SLUG"
BUILD="$ROOT/build/kaggle/fast_loop"
OUT="$ROOT/results/kaggle/$TASK/$(date +%Y%m%d_%H%M%S)"

# 1. One script = Kaggle header + embedded gemma_agent loop modules + our loop (unchanged)
rm -rf "$BUILD" && mkdir -p "$BUILD"
sed "s/__TASK__/$TASK/" "$ROOT/scripts/kaggle_fast_loop_header.py" > "$BUILD/fast_loop.py"
python3 - "$ROOT/src/gemma_agent" "$ROOT/submission/prompts/harness_rules.md" >> "$BUILD/fast_loop.py" <<'EOF'
import base64, pathlib, sys
src = pathlib.Path(sys.argv[1])
mods = {f"gemma_agent.{n}": base64.b64encode((src / f"{n}.py").read_bytes()).decode()
        for n in ("loop_config", "loop_tracing")}          # import order: tracing needs config
prompt = base64.b64encode(pathlib.Path(sys.argv[2]).read_bytes()).decode()
print(f"""
# ───── embedded submission prompt + src/gemma_agent loop modules (kernel = one file; no repo checkout) ─────
import base64 as _b64, types as _types
os.environ["AGENT_PROMPT"] = "/tmp/harness_rules.md"
Path(os.environ["AGENT_PROMPT"]).write_bytes(_b64.b64decode({prompt!r}))
_pkg = sys.modules.setdefault("gemma_agent", _types.ModuleType("gemma_agent"))
_pkg.__path__ = []
for _name, _code in {mods!r}.items():
    _mod = _types.ModuleType(_name)
    sys.modules[_name] = _mod
    setattr(_pkg, _name.split(".")[1], _mod)
    exec(compile(_b64.b64decode(_code), _name, "exec"), _mod.__dict__)
""")
EOF
cat "$ROOT/notebooks/03-fast-loop.py" >> "$BUILD/fast_loop.py"

cat > "$BUILD/kernel-metadata.json" <<EOF
{
  "id": "$KERNEL",
  "title": "$SLUG",
  "code_file": "fast_loop.py",
  "language": "python",
  "kernel_type": "script",
  "is_private": true,
  "enable_gpu": true,
  "enable_internet": false,
  "competition_sources": ["gemma-4-developer-agent"],
  "dataset_sources": ["metric/gemma-4-developer-agent-wheelhouse"],
  "model_sources": ["google/gemma-4/Other/gemma-4-31b-it-qat-w4a16-ct/2"],
  "kernel_sources": [],
  "docker_image": "gcr.io/kaggle-private-byod/python@sha256:37c64f7dd9c54116ecd1bcc88817c5469b88387388fade02bfa8bf3fc647d461",
  "machine_shape": "NvidiaL4"
}
EOF

# 2. Push (starts a new run)
echo "pushing $KERNEL (task $TASK)..."
kaggle kernels push -p "$BUILD"

# 3. Wait until it finishes
while :; do
  status="$(kaggle kernels status "$KERNEL" 2>&1 | tail -1)"
  echo "$(date +%H:%M:%S) $status"
  case "$status" in
    *[Cc]omplete*|*[Ee]rror*|*[Cc]ancel*) break ;;
  esac
  sleep 60
done

# 4. Download outputs + log
mkdir -p "$OUT"
kaggle kernels output "$KERNEL" -p "$OUT" >/dev/null
echo "results: $OUT"
ls -1 "$OUT"
[ -f "$OUT/grade.txt" ] && head -1 "$OUT/grade.txt" || echo "no grade.txt (check the log in $OUT)"
