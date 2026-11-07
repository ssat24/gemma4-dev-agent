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

## Big-model runtime gate (added for the 31B submission)
- The last 31B submission failed on time. Rule: projected full run = 120 x (mean minutes + 0.5) / 60 must be < 10.5 h.
- Kaggle 31B aider_flow (2026-10-29): mean 6.35 min -> ~13.7 h projected. 9 of 40 tasks stopped on `max_time`. INVALID under the gate.
- Any candidate must report mean minutes and count of `max_time` stops. A candidate that does not lower time is not a KEEP for the 31B track, even if it passes more tasks.
- Local MLX minutes are not the Kaggle minutes. Use them only to compare candidates with each other.

## Idea list (human-editable: add or cross out lines here)
| ID | Idea | Lever | Status |
| --- | --- | --- | --- |
| COMPACT-1 | Short commands: <=80 lines per read, one test file per run, no repeat of a passing run | prompt | proposed, next to test |
| COMPACT-2 | Compact agent: a sub-agent that shrinks repo_mapper output before architect/editor (fewer tokens, fewer turns) | pipeline | proposed, needs this file to widen the surface |
| FA-1 | Verifier runs the check snippet first | prompt | testing (local) |
| GM-1 | Budget line 28 -> 20 calls | prompt | proposed |
| GM-2 | Never stub out existing code to pass a check | prompt | proposed |
| CT-1 | Delete the IF STUCK section | prompt | proposed |
| CT-2 | Remove thinking_config from editor | config | proposed, weak: repo rules need thinking_budget |
| FA-2 | Architect must not emit READ placeholder | prompt | proposed |
| RF-1 | Grep-before-use rule | prompt | discarded (cap hits) |

To add an idea: add a row, then `automl-idea-*` agents read it. To run a row: the judge picks one, `automl-runner` runs it.

## Objective (human sets this; agents must obey it)
Two stages, one change per iteration, in this order:
1. **Minimum that fits.** Find the smallest working setup: pass the same tasks as the baseline with the lowest mean minutes and the fewest cap stops. Passing ground is never given up for speed. A candidate that drops a passing task is a DISCARD, even if faster.
2. **Max score.** From the minimum, iterate one change at a time for more passes. Keep rule unchanged: +2 over the pinned baseline on the same tasks.

The gate for the 31B submission is in the runtime section above (projected full run < 10.5 h). A setup that wins locally must also be measured on 31B cloud (`run_local.py --backend cloud`) before it counts for the submission.

Benchmark and scoreboard: `research/automl_small/benchmark.md` (agents update it after each run; the human reads it).
Pinned baseline: `research/automl_small/BASELINE_E4B_MLX.txt`. Do not change it without a human edit here.

## Surface widened (human edit, for multi-file candidates)
- A candidate may now be a DIRECTORY `candidates/<ID>/` of full files (new files allowed), overlaid on the base copy by `automl.py`. Example: `candidates/COMPACT-2/` adds a compactor sub-agent (`sub_agents/compactor.yaml`, `compactor.md`) and a new `agent.yaml`.
- Still one IDEA per run. A directory candidate counts as one change (one new stage).
- Still never: tests, task data, run_local.py, automl.py, monitor.py, submission/, reference/.

## Call efficiency (new primary metric for the 31B cap problem)
- Every 31B run so far ended at the 20-call cap. The score now depends on calls spent before the first real edit.
- Report per run: passes, passes per call, calls before first edit, cap stops.
- A candidate that keeps passes but cuts calls-before-edit is a KEEP candidate for the 31B track even without +2 on passes (the gate still applies).

## Idea list additions
| ID | Idea | Lever | Status |
| --- | --- | --- | --- |
| COMPACT-2 | Compactor sub-agent (no tools) between repo_mapper and architect: keeps only the lines the issue needs | pipeline (directory) | built, to test locally |
| DYN-1 | Dynamic prompt per task: route by issue type (bug fix / new option / message change) and inject only that type's rules | prompt, pipeline | proposed, needs design |
| CALL-1 | Edit-first budget: after the architect plan, the editor must edit before any read beyond the plan's lines | prompt | proposed |
| LW-1 | Per-tool-call spans to LangWatch (calls-before-edit visible per run) | monitor | proposed, needs hook in 03-fast-loop tool dispatch |
| MAP-1 | Repo-ast skill for the mapper (symbol index instead of grep) | pipeline | proposed |
Idea search results: `research/automl_small/ideas_search.md` (background agent, pending).

## Ideas from the search (research/automl_small/ideas_search.md), ranked
| ID | Idea | Lever | Why | Status |
| --- | --- | --- | --- | --- |
| EDIT10 | Edit-by-call-10 deadline written as a prompt rule (0 extra calls) | prompt | caps are reached before the first edit | proposed, next to test |
| READ100 | Read window of up to 100 lines | prompt | SWE-agent: 18.0% vs 12.7% full-file | proposed |
| LINT1 | Syntax check after each edit | prompt | SWE-agent linter guard: 18.0% vs 15.0% | proposed |
| LOC3 | Max 3 searches before the first edit | prompt | cuts localisation spend | proposed |
| ARCH-SPEC | Architect outputs a strict edit spec | prompt | weak evidence for E4B | proposed, low priority |
