# agent_eval: measure the agent before changing it

Order matters. Do not tune prompts, models or weights until steps 1-3 give a trusted number.

1. `benchmark/`  WHAT we measure: task list, who solves what (31B / E4B), fixed eval split (never trained on).
   `python3 research/agent_eval/benchmark/build_benchmark.py` -> BENCHMARK.md, task_status.csv.
2. `observe/`    SEE every run: send traces + scores to Langfuse.
   `.venv/bin/python research/agent_eval/observe/upload_run.py results/kaggle_eval/<run> [N]`
3. `evaluate/`   JUDGE honestly: outcome score, trajectory checks, failure taxonomy, regression gate (to build).
4. Only then: improve (prompts in research/automl_small, weights in research/finetune).

Lessons log: evaluate/LESSONS.md
