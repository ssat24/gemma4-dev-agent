# Benchmark v1 (tag-balanced, from v000 evidence)

Source: 4 usable v000 runs (3 dev runs + the stopped `all_1109_2137`, 21 of 129 tasks) + failure tags in `automl/failures.tsv`. NOT a full 129-task run (stopped by human). Small sample: tags flip between runs, treat as a guide.
Pick rule: judged by the question (issue title) and the tag. Passed tasks with a similar question = ONE cluster, one representative. Failed tasks = at least one per tag. `env_blocked` kept as controls (sandbox fault, not scored against the agent).

Run it: `ONLY_IDS="$(.venv/bin/python -I -c "import json;print(' '.join(json.load(open('automl/benchmark/benchmark.json'))['ids']))")" automl/tools/run_tier.sh vNNN all`

## PASSED (clustered)

| cluster | representative | members (same kind of question) | v000 passes | what it shows |
|---|---|---|---|---|
| requests small parse/URL fix | `requests_7315` Preserve leading slashes in `path_url` | `requests_7309` (Content-Type parsing), `requests_7427` (port bpo fix) | 4/4, 1/1, 1/1 | one-spot string/URL bug, clear expected output, few reads |
| rich small text/escape fix | `rich_3063` Fix escaping trailing backslash | `rich_3905` (progress.py tweak) | 3/3, 3/3 | one function, test names the exact behaviour |
| fastapi refactor/validation, small | `fastapi_15589` do not accept underscore headers | `fastapi_14372` (hashable `Depends`, 2/3) | 1/1 | issue states the new rule in one line |
| flaky pass (2 of 3) | `rich_3506` fix split cells | `rich_3894` (odd `__qualname__`), `rich_3882` (prompt markup) | 2/3 each | same task, different outcome: noise, not skill. Good for MIN_GAIN checks |

Common trait of passes: tiny gold patch, one file, expected value is in the issue text, agent finishes in 4-14 calls, under 2 min.

## FAILED (one or more per tag)

| tag | task | question | v000 evidence (latest run) | why it failed |
|---|---|---|---|---|
| tool_format_leak / empty patch | `fastapi_15023` | docs update for stream with `yield` (hard) | 2 calls, patch 0, 0.3 min | turn ended after 2 calls with no edit; "max continuation nudges (3) without patch" |
| tool_format_leak / empty patch | `rich_4070` | perf: defer imports (hard) | 2 calls, patch 0, 0.4 min | same: stopped at call 2, tree unedited = zero |
| understanding_failure (empty patch, budget left) | `fastapi_11194` | `File` after `Form` validation error | 2 calls, patch 0, 0.3 min, fails 3/3 | never edited; same early stop as above (3 of 3 runs) |
| bad_edit | `fastapi_14463` | OpenAPI `anyOf` ref duplication | 27 calls, patch 1.9 KB | `SyntaxError: unexpected character after line continuation` = literal `\n` written into the file |
| bad_edit | `rich_4077` | proxy `isatty` | 19 calls, patch 2.3 KB | same `SyntaxError` line-continuation error |
| wrong_fix | `rich_3278` | strip private escape sequences | 19 calls, patch 4.5 KB | `test_strip_private_escape_sequences[=]`, `[>]`, `[?]` assertion fails: handles some sequences, not all. Also tagged wrong_tool_selection in one run |
| wrong_fix | `rich_3043` | HTML export template | 20 calls, patch 5.1 KB (big) | `test_export_html*` assertion on output HTML differs: template changed but not to the expected text |
| wrong_fix | `fastapi_14986` | refactor OpenAPI / Swagger escaping | 23 calls, patch 1 KB | escape tests fail (`test_swagger_ui_escape`): partial refactor, behaviour broke |
| wrong_fix | `rich_4079` | inline table code (markdown) | 16 calls, patch 3 KB | `TypeError` in render + assertion fails: refactor changed a signature |
| too_much_iteration | `requests_6644` | trim leading path separators | 4 calls (last run) but 2 of 3 runs hit the iteration tag; test expects `/v:h`-style output, got a different string | ends with wrong string; earlier runs burned calls reading |

## env_blocked (controls, sandbox fault: starlette too new, `Router.__init__() got an unexpected keyword argument 'on_startup'`)

`fastapi_14266` (3/3 blocked), `fastapi_9555` (also wrong_tool_selection once), `fastapi_14791` (3/3 blocked). Also blocked in latest run, not in the set: `fastapi_14492`, `fastapi_14419`, `fastapi_14485`. They cannot pass here. Fixing needs a human `data/wheels` change (see program.md OPEN decision).

## Why failures happen, in one list (most to least)

1. Sandbox: `on_startup` / starlette (about half of the fastapi failures). Not the agent.
2. Empty patch after 2 calls: the agent stops before editing (hard tasks, long issues).
3. Literal `\n` in edits -> `SyntaxError` (bad_edit).
4. Partial fix: right file, some test cases still fail (rich escape / HTML / markdown).

## Tag coverage

| tag | tasks in benchmark |
|---|---|
| tool_format_leak | fastapi_15023, rich_4070 |
| understanding_failure | fastapi_11194 |
| bad_edit | fastapi_14463, rich_4077 |
| wrong_fix | rich_3278, rich_3043, fastapi_14986, rich_4079 |
| too_much_iteration | requests_6644 |
| wrong_tool_selection | rich_3278 (one run), fastapi_9555 (one run) |
| env_blocked | fastapi_14266, fastapi_9555, fastapi_14791 |
| pass clusters | requests_7315, rich_3063, fastapi_15589, rich_3506 |
