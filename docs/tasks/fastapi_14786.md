# fastapi_14786 — "🐛 Strip whitespaces from `Authorization` header credentials"

## Problem
- Base commit `eacbce24c9`. Created 2026-02-04. No hints.
- Problem statement is a full PR description: names the file, the function, and the fix (`param.strip()`).
- Bug: `get_authorization_scheme_param()` in `fastapi/security/utils.py` uses `str.partition(" ")`,
  so extra spaces stay in the credentials. `"Bearer   xxx"` → `"  xxx"`, `"Bearer xxx "` → `"xxx "`.
- RFC 6750: `1*SP` between scheme and token; `b64token` has no whitespace.

## What the hidden tests need
- `tests/test_security_http_base.py::test_security_http_base_with_whitespaces`
  — `HTTPBase(scheme="Other")`, header `"Other  foobar "` → 200, `{"scheme": "Other", "credentials": "foobar"}`.
- `tests/test_security_oauth2_authorization_code_bearer.py::test_token_with_whitespaces`
  — header `"Bearer  testtoken "` → 200, `{"token": "testtoken"}`.
- Existing tests in both files must still pass.

## Where the fix goes
| Spot | Note |
| --- | --- |
| `fastapi/security/utils.py` `get_authorization_scheme_param` | one-line fix. All callers get it. |
| Callers: `fastapi/security/http.py` (4×), `fastapi/security/oauth2.py` (2×) | no change needed if fix is in the helper |

Traps for the agent:
- Patching each caller instead of the helper → more code, easy to miss one.
- Changing scheme parsing (e.g. `split()`) → can break other cases. Keep `partition`, strip only `param`.
- Editing tests is not needed; hidden tests get applied.

## Expected result
- Easy task. Should pass. Good test of R4 workflow ("read problem statement, smallest fix at the named spot, run existing tests").

## Run only this task
```bash
scripts/run_local_eval.sh fastapi_14786
# or
swegemma eval --tasks data/tasks.jsonl --snapshots-dir data/snapshots \
  --submission-dir submission --results-dir results/local_tasks/fastapi_14786 \
  --sandbox docker --task-id fastapi_14786
```
