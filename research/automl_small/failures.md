# Why the E4B (MLX) baseline failed, easy set

Source: `results/automl_small/base_20261104_023001/` (logs, results.jsonl), patches in `/tmp/automl_small/base/<task>/patch.diff`.
Task set: easy only (`research/tasks/small_easy.txt`). Harness: aider flow bundle `bundles/base`.

| task | result (tests passing) | calls | root cause |
| --- | --- | --- | --- |
| fastapi_14616 | fail (1 of 4 tests) | 14 | Wrong fix. The model invented `field.field_info.is_multi_value`, an attribute that does not exist in FastAPI. Adding that condition to `_get_multidict_value` broke list params for Form, Query and Header (`AttributeError: 'Header' object has no attribute 'is_multi_value'`). It never read the `FieldInfo` class, and it never checked that the attribute existed before submitting. |
| fastapi_15589 | fail (5 of 7 tests) | 11 | Inverted condition. For `convert_underscores=True`, the test expects `x_user_id` to be read as `x-user-id`. The patch added `and "_" not in field.name`, so names WITH underscores skip the conversion, the exact case that needs it. Test result: `{'x_user_id': 'underscore-value'} != {'x_user_id': 'hyphenated-value'}`. The model did not re-derive the rule from the issue wording. |
| requests_7328 | fail (333 of 336 tests) | 13 | Deleted code instead of fixing it. The model replaced the two history lines (`hist.append(resp)`, `resp.history = hist[1:]`) with `pass`. Redirect history is now never built, so `test_redirect_history_no_self_reference` and both `TOO_MANY_REDIRECTS` tests fail. The issue asked for a narrow change, and the model removed the behaviour the tests check. |
| rich_2725 | fail (15 of 19 tests) | 10 | Wrong mapping. The patch swapped the source lines for `mid` and `foot` (`line4` <-> `line7`), so the box characters come out in the wrong rows. The output differs from the expected box string. |
| rich_3454 | fail (82 of 83 tests) | 4 | No patch. The run stopped after 3 nudges with `max_nudges` and an empty patch (0 chars). It never edited a file, so it scored 0. |
| requests_7309 | PASS | 13 | 207 of 207 tests. |
| requests_7315 | PASS | 16 | 1 of 1 test. |

## Pattern
- MLX easy set final: 2 of 7 pass. One task had an empty patch (rich_3454): the model stalled and never edited.
- Three different failure types in 3 failed tasks: wrong logic (fastapi_15589), invented API (fastapi_14616), deleted behaviour (requests_7328).
- Both failures are in the right file, so localisation works. The fix logic is wrong.
- Both failures came from guessing a fact (an attribute name, a boolean's direction), not from reading the code path that decides it.
- A cheap check would catch both: `grep` the attribute before using it, and run the issue's own example before submit. The verifier stage in the bundle did not force this.

## Next (AutoML candidates, one change each)
- Prompt rule: "Before you use a field or attribute in a new line, `grep -n` that exact name in the repo. If it is not found, do not use it."
- Prompt rule: "Write the expected value from the issue, then check the sign of your condition against one example from the issue."
- Both are generic and contain no task names, so no leakage.

## RF-1 candidate (grep-before-use + condition-direction rules) · DISCARD
Result: 2/7 vs baseline 2/7 (+0). Same two passes (requests_7309, requests_7315).
- Budget cap: 4 of 7 hit the 20-call cap (fastapi_14616, fastapi_15589, requests_7328, rich_2725). Baseline hit it on none.
- New regression: requests_7328 (baseline 333 tests passing) ended at the cap with 0 tests run. An earlier log showed an IndentationError in sessions.py from the patch.
- The grep rule costs calls before the edit lands. The condition-direction rule did not change any outcome.
Decision: discard (keep rule needs +2). Bundle kept at bundles/RF-1 for the record.
