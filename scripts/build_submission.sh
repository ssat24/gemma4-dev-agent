#!/usr/bin/env bash
# Zip submission/ into build/submission.zip (files at zip root).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
"$ROOT/scripts/sync_prompt.sh"
"$ROOT/scripts/check_submission.sh"
mkdir -p "$ROOT/build"
rm -f "$ROOT/build/submission.zip"
cd "$ROOT/submission"
zip -r "$ROOT/build/submission.zip" . -x '*.gitkeep' -x '*.DS_Store'
unzip -l "$ROOT/build/submission.zip"
