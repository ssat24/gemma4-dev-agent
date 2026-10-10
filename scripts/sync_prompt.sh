#!/usr/bin/env bash
# Sync prompts/system.md (our editable system prompt) into submission/prompts/harness_rules.md.
# Result = system.md + blank line + the "# HARNESS RULES" block (kept as is, never weakened).
# --check: exit 1 if harness_rules.md is out of sync (used by check_submission.sh).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/prompts/system.md"
DST="$ROOT/submission/prompts/harness_rules.md"
MARK='^# HARNESS RULES'

grep -q "$MARK" "$DST" || { echo "FAIL: '# HARNESS RULES' block missing in $DST"; exit 1; }
want="$(cat "$SRC"; echo; sed -n "/$MARK/,\$p" "$DST")"

if [ "${1:-}" = "--check" ]; then
  [ "$want" = "$(cat "$DST")" ] || { echo "FAIL: $DST out of sync with prompts/system.md (run scripts/sync_prompt.sh)"; exit 1; }
  exit 0
fi
printf '%s\n' "$want" > "$DST"
echo "synced prompts/system.md -> submission/prompts/harness_rules.md"
