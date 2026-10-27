#!/usr/bin/env bash
# Run research/nav/navigator.py on a Kaggle GPU (E4B small model on vLLM), then download results.jsonl.
# Usage: scripts/kaggle_nav.sh [split] [threads]
# Needs: ~/.kaggle/access_token. Results: results/nav/kaggle_<timestamp>/
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SPLIT="${1:-val}"
THREADS="${2:-8}"
USER_NAME="${KAGGLE_USER:-$(kaggle config view | awk '/username:/ {print $3}')}"
SLUG="gemma4-nav-e4b"
KERNEL="$USER_NAME/$SLUG"
BUILD="$ROOT/build/kaggle/nav"
OUT="$ROOT/results/nav/kaggle_$(date +%Y%m%d_%H%M%S)"

# 1. One script = Kaggle header (wheelhouse, vLLM E4B) + embedded navigator bundle + run
rm -rf "$BUILD" && mkdir -p "$BUILD"
BUNDLE="$(cd "$ROOT" && COPYFILE_DISABLE=1 tar czf - --exclude __pycache__ \
  research/nav/navigator.py research/nav/seed_nav.md "research/nav/data/$SPLIT.jsonl" \
  submission/skills/repo-ast | base64 | tr -d '\n')"
python3 - "$ROOT/scripts/kaggle_nav_header.py" "$SPLIT" "$THREADS" "$BUNDLE" > "$BUILD/nav.py" <<'PY'
import sys
src, split, threads, bundle = sys.argv[1:]
print(open(src).read().replace("__SPLIT__", split).replace("__THREADS__", threads).replace("__BUNDLE__", bundle), end="")
PY

# no internet (competition source): dspy wheels come from our own private dataset (pip download, see docs)
cat > "$BUILD/kernel-metadata.json" <<EOF2
{
  "id": "$KERNEL",
  "title": "$SLUG",
  "code_file": "nav.py",
  "language": "python",
  "kernel_type": "script",
  "is_private": true,
  "enable_gpu": true,
  "enable_internet": false,
  "competition_sources": ["gemma-4-developer-agent"],
  "dataset_sources": ["metric/gemma-4-developer-agent-wheelhouse", "$USER_NAME/gemma4-nav-dspy-wheels"],
  "model_sources": ["google/gemma-4/Other/gemma-4-e4b-it-qat-w4a16-ct/2"],
  "kernel_sources": [],
  "docker_image": "gcr.io/kaggle-private-byod/python@sha256:37c64f7dd9c54116ecd1bcc88817c5469b88387388fade02bfa8bf3fc647d461",
  "machine_shape": "NvidiaL4"
}
EOF2

# 2. Push (starts a new run)
echo "pushing $KERNEL (split $SPLIT, $THREADS threads)..."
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
[ -f "$OUT/nav_stdout.txt" ] && grep -A40 "^id " "$OUT/nav_stdout.txt" || echo "no nav_stdout.txt (check the log in $OUT)"
