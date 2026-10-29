#!/usr/bin/env bash
# Fast-loop benchmark: run notebooks/03-fast-loop.py on tasks one by one, one CSV row per task.
# Usage: [BACKENDS="local cloud"] scripts/bench_fast.sh [--gold] task_id...   (--gold = apply real patch, no model: env sanity check)
#   BACKENDS: local = small gemma4:e4b, local-e2b = gemma4:e2b (local ollama), cloud = big gemma4:31b on Ollama Cloud (default)
# Output: results/bench/<run>/{summary.csv,<task>.log}
set -uo pipefail
BACKENDS=${BACKENDS:-cloud}
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
GOLD=0; [ "${1:-}" = "--gold" ] && { GOLD=1; shift; }
OUT="$ROOT/results/bench/$(date +%Y%m%d_%H%M%S)$([ $GOLD = 1 ] && echo _gold)"
mkdir -p "$OUT"
PROMPT=$(shasum "$ROOT/submission/prompts/harness_rules.md" | cut -c1-8)
echo "backend,task,difficulty,pass,regress,tests_passed,tests_failed,steps,minutes,peak_ctx,stop_reason,prompt" > "$OUT/summary.csv"

for B in $BACKENDS; do
for TASK in "$@"; do
  LOG="$OUT/$B.$TASK.log"
  echo "▶ $B $TASK"
  BACKEND=$B TASK=$TASK GOLD=$GOLD "$ROOT/.venv/bin/python" -u "$ROOT/notebooks/03-fast-loop.py" > "$LOG" 2>&1
  pass=$(grep -q '✅ PASS' "$LOG" && echo 1 || echo 0)
  reg=$(grep -q '^REGRESSION: none' "$LOG" && echo 0 || (grep -q '^REGRESSION:' "$LOG" && echo 1 || echo ''))   # 1 = patch broke an existing test
  tests=$(grep -oE "^tests: .*" "$LOG" | tail -1)
  tp=$(sed -nE "s/.*'passed': ([0-9]+).*/\1/p" <<<"$tests"); tf=$(sed -nE "s/.*'failed': ([0-9]+), 'errors': ([0-9]+).*/\1+\2/p" <<<"$tests")
  [ -z "$tests" ] && { s=$(grep -oE '[0-9]+ (passed|failed|error)' "$LOG" | tail -3 | tr '\n' ' '); tp=$(grep -oE '[0-9]+ passed' <<<"$s" | cut -d' ' -f1); tf=$(grep -oE '[0-9]+ (failed|error)' <<<"$s" | cut -d' ' -f1 | paste -sd+ -); }
  stop=$(grep -oE "^stopped: .*" "$LOG" | tail -1)
  steps=$(sed -nE "s/.*'steps': ([0-9]+).*/\1/p" <<<"$stop"); mins=$(sed -nE "s/.*'minutes': ([0-9.]+).*/\1/p" <<<"$stop")
  reason=$(sed -nE "s/.*'reason': '([^']+)'.*/\1/p" <<<"$stop")
  peak=$(sed -nE "s/.*'peak_vs_context': ([0-9.]+).*/\1/p" "$LOG" | tail -1)
  grep -q Traceback "$LOG" && [ -z "$stop" ] && [ $GOLD = 0 ] && reason=crash
  diff=$(grep -m1 "^$TASK," "$ROOT/research/tasks/difficulty.csv" 2>/dev/null | cut -d, -f3)
  echo "$B,$TASK,${diff:-unknown},$pass,$reg,${tp:-0},${tf:-0},${steps:-},${mins:-},${peak:-},${reason:-},$PROMPT" | tee -a "$OUT/summary.csv"
done
done
echo; column -s, -t "$OUT/summary.csv"; echo "→ $OUT"
