#!/usr/bin/env bash
# Zip submission/ into build/submission.zip (files at zip root).
# TRACK=small [SMALL_MODEL=gemma-4-e2b-it-qat-w4a16-ct]: copy submission/ to build/submission_small/,
#   swap every model: line to the small model (default E4B), zip to build/submission_small.zip.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TRACK="${TRACK:-main}"
"$ROOT/scripts/sync_prompt.sh"
mkdir -p "$ROOT/build"
if [ "$TRACK" = small ]; then
  SUB="$ROOT/build/submission_small"; ZIP="$ROOT/build/submission_small.zip"
  rm -rf "$SUB"; cp -R "$ROOT/submission" "$SUB"
  find "$SUB" \( -name '*.yaml' -o -name '*.yml' \) -exec \
    sed -i '' -E "s/^([[:space:]]*model:[[:space:]]*).*/\1${SMALL_MODEL:-gemma-4-e4b-it-qat-w4a16-ct}/" {} +
  # Short aider-style prompt for the small model (SMALL_PROMPT=none keeps the 31B prompt)
  if [ "${SMALL_PROMPT:-$ROOT/prompts/system_small.md}" != none ]; then
    HR="$SUB/prompts/harness_rules.md"
    { cat "${SMALL_PROMPT:-$ROOT/prompts/system_small.md}"; echo; sed -n '/^# HARNESS RULES/,$p' "$HR"; } > "$HR.new" && mv "$HR.new" "$HR"
  fi
else
  SUB="$ROOT/submission"; ZIP="$ROOT/build/submission.zip"
fi
SUB="$SUB" TRACK="$TRACK" "$ROOT/scripts/check_submission.sh"
rm -f "$ZIP"
cd "$SUB"
zip -r "$ZIP" . -x '*.gitkeep' -x '*.DS_Store'
unzip -l "$ZIP"
