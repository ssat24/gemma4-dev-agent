# Benchmark log

Fast loop (`scripts/bench_fast.sh`), Ollama cloud `gemma4:31b`. Not the competition W4A16 model: a signal only.
Every run also lands in Langfuse (trace + `pass` scores). Raw logs: `results/bench/<run>/`.

## Runs

| Date | Task | Prompt | Setup | Pass | Tests (pass/fail) | Steps | Min | Peak ctx | Stop | Trace |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-10-10 | fastapi_14266 | 96f706b8 | prompt v2 | ❌ | 2/2 | 100 | 6.6 | 2.48 | max_tool_calls | – |
| 2026-10-10 | fastapi_13207 | 96f706b8 | prompt v2 | ✅ | 6/0 | 25 | 1.0 | 0.83 | submitted | – |
| 2026-10-10 | fastapi_14487 | 96f706b8 | prompt v2 | ❌ | 3/1 | 38 | 3.7 | 0.68 | submitted | – |
| 2026-10-10 | fastapi_14463 | 96f706b8 | prompt v2 | ❌ | 0/1 | 1 | 1.0 | 0.30 | submitted | – |
| 2026-10-11 | fastapi_14786 | a05bfecf | prompt v3 + repo-ast | ✅ | 9/0 | 16 | 0.4 | 0.32 | submitted | [trace](https://cloud.langfuse.com/project/cmv1m0y2t054ead0egnjrd0f4/traces/d77ee31c4274c52ccfe87a2fd7f7aeb2) |
| 2026-10-11 | fastapi_14463 | a05bfecf | prompt v3 + repo-ast | ✅ | 1/0 | 17 | 0.9 | 0.41 | submitted | [trace](https://cloud.langfuse.com/project/cmv1m0y2t054ead0egnjrd0f4/traces/32ac62b830a1b343f9c273e89418a39a) |

## Notes per run

### 2026-10-11 fastapi_14786 (prompt v3 + repo-ast) ✅
- Patch: `param.strip()` in `get_authorization_scheme_param`. Right spot, one line.
- Issues: `write_file` to `/tmp` → path error, wrote `repro.py` in workspace instead (deleted later).
  `repo-ast tests` with no arg → usage text. `tests fastapi/security/utils.py` → no results (tests reach it via callers).
  Ran only `test_security_http_bearer.py`, not http_base / oauth2.

### 2026-10-11 fastapi_14463 (prompt v3 + repo-ast) ✅ (was ❌ after 1 step on v2)
- Patch: `additional_response.copy()` → `copy.deepcopy(...)` in `get_openapi_path` (`fastapi/openapi/utils.py`). Shallow copy shared nested `content` dict → `anyOf` grew per route.
- Issues: same `write_file` to `/tmp` path error (step 1). Repro written but never run BEFORE the fix (skipped "must fail first").
  `repo-ast tests fastapi/openapi/utils.py` → no results again; fell back to `find`.
