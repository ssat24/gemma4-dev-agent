# AutoML program: small track (E4B) on the easy set

This is the ONLY file a human edits to steer the search. Agents read it first and follow it.
Everything else (scripts, agents, bundles) is code the agents own. If this file and another file disagree, this file wins.

## Goal
Raise the number of passing tasks for the E4B small agent on the easy set, with one change per iteration.

## Metric and task set
- Task list: `research/tasks/small_easy.txt` (7 tasks). Easy only. Do not add other tasks without a human edit here.
- Score = passing tasks out of 7, from `results/automl_small/<run>/results.jsonl`.
- Model: local MLX E4B (`--backend local-mlx`, `gemma4-e4b-mlx-32k`). Local numbers are a signal, not the Kaggle score.

## Baseline
- Current best bundle: `research/automl_small/bundles/base`.
- Baseline score: the latest `results/automl_small/base_*` run (2 of 7 at the time of writing).
- Re-run the baseline if the best bundle changes (automl.py does this via the keep step).

## Editable surface (what a candidate may change)
- ONE file in the bundle: `prompts/harness_rules.md`, `sub_agents/*.md`, `editor.yaml`, `sub_agents/*.yaml`, or `configs/sampling.yaml`.
- Never edit: tests, task data, `run_local.py`, `automl.py`, `monitor.py`, anything under `submission/`, anything under `reference/`.
- Never put task names, file names, function names or gold patch text from any task into a prompt. Rules must be generic.
- Keep the harness block and the tool list unchanged.

## Budget and limits
- One candidate = one change = one 7-task run. Serial only: one local model at a time (the laptop overheats).
- Per task: 20 tool calls, 5 min (from `eval_config.yaml`). Do not raise these in a candidate.

## Keep rule
- KEEP if candidate passes >= baseline + 2 on the same 7 tasks (script default `MIN_GAIN=2`).
- Otherwise DISCARD. Discards stay in `bundles/<ID>/` and `ideas.tsv` as a record.
- Tie with a shorter prompt is a KEEP only if a human says so here.
- Any candidate that breaks a previously passing test (new IndentationError, import error, 0 tests run) is an automatic DISCARD, whatever the score.

## Idea sources (run in parallel, read-only)
Three idea agents, each with one persona. Each reads this file, `evidence.md`, `failures.md`, `ideas.tsv`, and the bundle. None edits the bundle.
- `automl-idea-grandmaster`: proven levers for small models (short explicit rules, budgets, call order).
- `automl-idea-failure`: targets the biggest failure class in `failures.md`.
- `automl-idea-contrarian`: removal ideas (delete a rule, stage or tool that the logs show unused).

Each agent writes at most 2 candidates to `candidates/<ID>.diff`:
- IDs: `GM-n`, `FA-n`, `CT-n`.
- Format: unified diff, paths relative to the bundle, applicable with `patch -p1`.
- Plus one line per idea in `ideas.tsv` (status `proposed`), with the reason and the failure class it targets.
- Reject an idea that repeats a row marked `discard` in `ideas.tsv` unless it cites new evidence.

## Loop (one iteration)
1. Read `ideas.tsv` and `failures.md`. Pick the next `proposed` candidate with the largest expected gain. Ties: the one with the smallest diff.
2. Run `.venv/bin/python research/automl_small/automl.py <ID> --change "<one line>"`.
3. The script prints `KEEP` or `DISCARD` and updates `ideas.tsv`.
4. The runner agent (`automl-runner`) reports the numbers and any new failure reason. Main session appends to `failures.md` if the failure is new.
5. Stop after 3 DISCARDs in a row on the same lever (lever exhausted). Write it in `failures.md` and stop.
6. Commit the notes (not `results/`, not `build/`). Push to `automl-small-e4b` only if a human asks.

## Roles (agents)
- `automl-idea-grandmaster`, `automl-idea-failure`, `automl-idea-contrarian`: propose candidates. Haiku. No edits outside `candidates/` and `ideas.tsv`.
- `automl-runner`: runs `automl.py` for one candidate, reports the result table. Haiku. No edits to bundles or source.
- Main session: spawns the three idea agents in parallel, runs candidates one at a time, decides nothing by feel, uses only the keep rule.

## Stop conditions
- A candidate is KEEP and the new baseline is stable.
- 3 DISCARDs in a row on the same lever.
- The human stops it.

## Notes for the human
- To change what the search tries: edit this file (for example, widen the editable surface, change MIN_GAIN, add a task set).
- To read results: `ideas.tsv` (one row per idea), `failures.md` (why tasks failed), `results/automl_small/` (raw runs).
