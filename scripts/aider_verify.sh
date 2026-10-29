#!/usr/bin/env bash
# After an aider session: grade the result like the competition does, then log to Langfuse.
# usage: scripts/aider_verify.sh <task_id>
# Makes a venv in the work copy (first run installs deps, needs internet), applies the hidden
# test_patch on top of aider's edits, runs those tests, sends trace + resolved score to Langfuse.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
T="${1:?task id}"; W="/tmp/aider_$T"
[ -d "$W/.git" ] || { echo "no work copy $W: run scripts/aider_task.sh $T first"; exit 1; }
cd "$W"
if [ ! -x .venv/bin/pytest ]; then
  uv venv -q .venv
  uv pip install -q -p .venv/bin/python -e ".[all]" pytest dirty-equals inline-snapshot "anyio[trio]>=3.2.1,<4.10" \
     pyyaml flask PyJWT "pwdlib[argon2]" sqlmodel httpx
fi
python3 - "$ROOT" "$T" <<'PY'
import json, re, sys
root, t = sys.argv[1:3]
for l in open(f"{root}/data/tasks.jsonl"):
    d = json.loads(l)
    if d["instance_id"] == t:
        open(".hidden_test.patch", "w").write(d["test_patch"].rstrip("\n") + "\n")   # dataset patch lacks final newline
        open(".hidden_tests.txt", "w").write(" ".join(re.findall(r"^\+\+\+ b/(.*)", d["test_patch"], re.M)))
PY
git diff -- . ':!.aider*' ':!ISSUE.txt' ':!.hidden*' ':!.venv' > aider_result.patch || true
echo "aider patch: $(wc -l < aider_result.patch) lines"
git apply .hidden_test.patch || { echo "ERROR: hidden test_patch did not apply (aider edited the same test file?)"; exit 1; }
set +e
.venv/bin/pytest -W "ignore::DeprecationWarning" $(cat .hidden_tests.txt) -q -x 2>&1 | tail -25; RC=${PIPESTATUS[0]}
set -e
echo "hidden tests exit: $RC"
# regression: existing OpenAPI/response-model tests must still pass (competition also checks previously passing tests)
set +e
.venv/bin/pytest -W "ignore::DeprecationWarning" -q -p no:cacheprovider tests/test_openapi*.py tests/test_response_model*.py tests/test_schema_extra_examples.py 2>&1 | tail -6; RC2=${PIPESTATUS[0]}
set -e
[ "$RC" -eq 0 ] && [ "$RC2" -eq 0 ] || RC=1
echo "pytest exit: $RC  (0 = resolved: hidden tests + regression both pass)"
"$ROOT/.venv/bin/python" "$ROOT/scripts/aider_to_langfuse.py" "$T" "$W" "$RC"
