# gemma4-dev-agent

Kaggle "Gemma 4 Developer Agent" competition entry.

## Layout

```
submission/       # our agent (built from scratch) -> zipped for Kaggle
  agent.yaml      # required root agent (todo)
  eval_config.yaml
  prompts/ configs/ sub_agents/ adapters/
scripts/          # build_submission.sh -> build/submission.zip
notebooks/local/  # local (Mac, CPU) experiments
reference/        # public Kaggle notebooks, read-only reference
data/             # competition data (gitignored, ~21G)
harness_wheels/   # swegemma / adk wheels (gitignored)
```

## Run one task locally

```bash
swegemma eval --tasks data/tasks.jsonl --snapshots-dir data/snapshots \
  --submission-dir submission --results-dir results/run_01 \
  --sandbox docker --task-id fastapi_15661
```
