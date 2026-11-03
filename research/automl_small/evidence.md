# Evidence for the small-track AutoML loop (E4B, local)

Facts only. Add a line each time a run finishes. Numbers come from logs, not memory.

- Target model: `gemma-4-e4b-it-qat-w4a16-ct` (Small Model Prize). Local stand-in: ollama `gemma4-e4b-32k`
  (GGUF, not the W4A16 vLLM model: a signal only).
- Bundle under test: `research/automl_small/bundles/base` (copy of `build/submission_small`, aider flow:
  repo_mapper -> architect -> editor + verifier).
- Task set: `research/tasks/small_easy.txt` (7 tasks, easy). Noise: 7 tasks cannot show a gain under about
  3 passes. Treat any single-task change as noise.
- Known E4B history (Kaggle vLLM, from memory notes): 1/8, 1/8, 1/16 vs 31B 7-8/40. Not reproduced locally yet.
- 31B reference (Ollama cloud, aider flow, `results.tsv` r6): 17/40. Fixed-budget baseline.
- First E4B local run, `fastapi_15661` (`results/bench/20261104_014731`): 0/1. 21 steps. Loop on
  `.github/DISCUSSION_TEMPLATE` (file-not-found and IsADirectoryError, 10+ calls). Patch missed the NEW FILE from the plan
  (`scripts/prepare_release.py`), test failed with ModuleNotFoundError.
- Per-task budgets (eval_config): 20 tool calls, 5 min, 40 turns, 240 s per command.
