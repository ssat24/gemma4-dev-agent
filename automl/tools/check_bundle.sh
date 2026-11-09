#!/usr/bin/env bash
# Thin wrapper: run the bundle validator with the repo venv python (isolated mode).
set -u
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
"$repo/.venv/bin/python" -I "$here/check_bundle.py" "$@"
exit $?
