# gemma4-dev-agent

Kaggle "Gemma 4 Developer Agent" competition entry.

## Layout

```
submission/       # our agent (built from scratch) -> zipped for Kaggle
  agent.yaml      # required root agent (todo)
  eval_config.yaml
  prompts/ configs/ sub_agents/ adapters/
  prompts/harness_rules.md  # mandatory agent rules (from harness README)
configs/          # local_models.yaml: competition model name -> local llama.cpp
scripts/          # check_submission.sh, build_submission.sh, serve_llama.sh, run_local_eval.sh
tasks/            # per-task notes (fastapi_15661.md)
CLAUDE.md         # mandatory repo rules
notebooks/local/  # local (Mac, CPU) experiments
reference/        # public Kaggle notebooks, read-only reference
data/             # competition data (gitignored, ~21G)
harness_wheels/   # swegemma / adk wheels (gitignored)
```

## Run one task locally

```bash
scripts/serve_llama.sh                     # terminal 1: Gemma 4 31B GGUF on :8080
docker build -t swebench-sandbox:latest -f data/docker/Dockerfile.sandbox data/docker   # once
scripts/run_local_eval.sh fastapi_15661    # terminal 2
```

## Build for Kaggle

```bash
scripts/build_submission.sh   # runs check_submission.sh, then zips -> build/submission.zip
```
