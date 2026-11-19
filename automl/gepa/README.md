# automl/gepa: GEPA optimiser for the system prompt (outside the FIXED RULES block)

Local tooling only. Does not touch `automl/tools/`, `split.json`, `data/`, `program.md`, versions, `submission/`. No Kaggle, no commits.
Env (outside repo): `uv venv ~/.venvs/gepa --python 3.12 && uv pip install --python ~/.venvs/gepa/bin/python gepa litellm` (gepa 0.1.4).

```
~/.venvs/gepa/bin/python automl/gepa/optimize.py --dry-run --budget 8 --out build/gepa/dry1   # 5 tasks, ~5 min
~/.venvs/gepa/bin/python automl/gepa/optimize.py --budget 300 --minibatch 4 --out build/gepa/runA  # real run
~/.venvs/gepa/bin/python automl/gepa/final_test.py --prompt-file build/gepa/runA/best_system.md --runs 3  # dev+check, human decides
```
Needs Docker, image `swebench-sandbox:amd64`, `OLLAMA_API_KEY` in env (never printed). Stop a run gracefully: `touch build/gepa/<run>/gepa/gepa.stop`. Outputs (gitignored): `build/gepa/<run>/` = `best_system.md` (with fixed block), `candidates/`, `evals/` + `evals.jsonl` (per task pass, tags), `reflection_NNN.md` (full reflection prompt + answer), `gepa_harness.log`, `gepa/` (GEPA state; resume by rerunning with the same `--out` is untested).

How it works: GEPA (`optimize_anything`) evolves one text = v000 system prompt minus the FIXED RULES block. Every candidate is re-assembled (block verbatim from `program.md` at the top), staged as a v000 bundle copy and run by the unchanged `run_tier.sh` (throwaway dir `automl/versions/vlabgepa_*`, gitignored, removed after the run; results in `results/automl/vlabgepa_*`). Scoring and failure tags come from `score.py` (`score_run`). Reward per task = 1 if resolved else 0. Side info for reflection per task: pass/fail, tag, calls, minutes, empty patch, tool-format-leak flag, first edit call, first 10 commands, final agent message, last 600 chars of test output.

Task sets (`lib.make_split`): `reserve` tier minus env_blocked (static wheel check + `failures.tsv`) = 61 tasks, stratified by repo, seed 20261114: 32 train, 29 val. Asserts no smoke/dev/check id. dev + check stay untouched for `final_test.py`.

Budget math: 1 metric call = 1 task rollout. Seed eval costs |val| = 29. Each GEPA iteration = K (parent minibatch) + K (child minibatch) + 29 more only if the child beats the parent on the minibatch (strict improvement). `--budget 300`, K=4: seed 29, then about 8 calls per rejected iteration or about 37 per accepted one, so roughly 12 to 25 iterations and 3 to 8 accepted candidates. The stop check runs only at the start of an iteration, so the budget can be overshot by up to one iteration (dry run: budget 8, used 10). Measured (dry run, 2 rollouts per batch): 0.9 to 2.7 min mean per task, 0.6 to 1.7 min wall per rollout; at 4 parallel expect about 0.5 to 0.7 min wall per rollout, so `--budget 300` is about 2.5 to 3.5 h. The reflection LM (Ollama Cloud `gemma4:31b`, LiteLLM `ollama_chat/`) takes about 10 s per call.

Guards (candidate scores 0 without a rollout, reason in the log and fed back to the reflection LM): empty; mentions FIXED RULES; > 8000 chars after assembly; repo/package names (fastapi, httpx, starlette, textual, ...; rich/requests/encode only in code-like contexts), task ids, file basenames and function/class names harvested from `data/tasks.jsonl` patches (the v000 seed is grandfathered: only names beyond its own count are rejected); `check_bundle.py` fail (banned tools, gold-patch line leak, ...). Runs stop on `--max-hours` or after 2 batches in a row with no result at all. Tasks with no result or 0 tool calls are retried once (backend hiccup).

Env-blocked learning: tasks that end `env_blocked` in >= 2 rollouts and never otherwise are stored in `build/gepa/env_blocked_seen.json` (all runs), skipped (score 0, no rollout) and left out of future splits. In the dry runs `requests_6592`, `requests_6589` and `fastapi_14430` were learned as blocked. The split therefore depends on that file: `--show-split` prints the current one.

Caveats: local hosted 31B is not the Kaggle W4A16 vLLM model; reserve is hard-heavy (1 easy, 12 medium, 19 hard in train), so pass rates are low and noisy (binary reward, 4-task minibatch): treat the best prompt as a candidate, confirm with `final_test.py` (3 runs) against a v000 control, and never promote or submit without the human.
