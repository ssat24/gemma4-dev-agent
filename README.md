# gemma4-dev-agent

Kaggle "Gemma 4 Developer Agent" competition entry.

## Task

Build a software-engineering agent on **Gemma 4** that reads a real GitHub issue,
edits a Python repository inside a sandbox, and produces a patch that makes hidden tests pass.

- Submission = declarative bundle (YAML + prompts, optional LoRA adapters). No Python code.
- Model: `gemma-4-31b-it-qat-w4a16-ct` on vLLM, 4× L4, 32k context.
- Per task: agent edits `/workspace` (Container A) → `git diff` → applied with hidden `test_patch` in fresh Container B → pytest exit 0 = resolved.
- Score = resolved tasks / total tasks.
- Limits: 60 min/task, 300 s/command, 5000-char output, 150 lines per `read_file`, offline.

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
