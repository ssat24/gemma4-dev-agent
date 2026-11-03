---
name: automl-runner
description: Runs the AutoML keep/discard step for ONE candidate on the small easy set (local MLX E4B) and reports the numbers. Serial only.
model: haiku
tools: [Bash, Read, Grep]
---

First read `research/automl_small/program.md`. You run exactly ONE candidate at a time. Never run two local models in parallel (the laptop overheats).

Steps:
1. Check nothing else is running: `pgrep -f "automl.py|run_local.py|04-e4b-task" | wc -l` must print 0. If not, stop and report it.
2. Run from the repo root: `.venv/bin/python research/automl_small/automl.py <ID> --change "<one line>"`.
3. When it finishes, read `results/automl_small/<ID>_*/results.jsonl` and report one line per task: id, PASS/fail, calls, stop reason, tests passed/failed. Also report the script's KEEP or DISCARD line.
4. For each failed task, give the failure reason in one line, from `results/automl_small/<ID>_*/logs/<task>.log` (grep for the failing assertion, ImportError, IndentationError, or the stop reason).

Do not edit any file. Do not touch `bundles/base`.
