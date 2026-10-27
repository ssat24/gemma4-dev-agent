# gemma4-dev-agent

Kaggle "Gemma 4 Developer Agent" competition entry.

## Task

Build a software-engineering agent on **Gemma 4** that reads a real GitHub issue,
edits a Python repository inside a sandbox, and produces a patch that makes hidden tests pass.

- Submission = declarative bundle (YAML + prompts, optional LoRA adapters). No Python code.
- Model: `gemma-4-31b-it-qat-w4a16-ct` on vLLM, 4× L4, 32k context.
- Per task: agent edits `/workspace` (Container A) → `git diff` → applied with hidden `test_patch` in fresh Container B → pytest exit 0 = resolved.
- Score = resolved tasks / total tasks.
- Bonus: $10k Small Model Prize for the best E2B/E4B submission (see `docs/small_model_prize.md`).

### Small Model Prize (additional $10,000)

Dedicated to small-footprint developer agents.

- **Award**: $10,000 to the highest-ranking submission using **Gemma E2B or Gemma E4B**. Final scores come from private test set performance. Same submission rules and tie-breaking as the main track.
- **Eligibility**: the submission must explicitly use E2B or E4B as the base model, and must be one of the team's **two selected final submissions**. LoRA fine-tuning is allowed, same as the main track.
- **Daily leaderboard**: a separate Kaggle notebook is released and updated daily with public standings for eligible small-model entries.
- **Cross-track**: eligible submissions stay fully eligible for general leaderboard awards and the Paper Track.
- **Deadline**: same as the main track prizes.
- Allowed aliases: `gemma-4-e4b-it-qat-w4a16-ct`, `gemma-4-e2b-it-qat-w4a16-ct`. Notes and checklist: `docs/small_model_prize.md`.
- Limits: 60 min/task, 300 s/command, 5000-char output, 150 lines per `read_file`, offline.

## Layout

```
├── submission/              # DELIVERABLE: declarative agent bundle → build/submission.zip
│   ├── agent.yaml           #   root agent: 1 LlmAgent, 6 harness tools, instruction = prompts/harness_rules.md
│   ├── eval_config.yaml     #   per-task budgets (8 min, 28 calls, 80 turns; bundle v4)
│   ├── prompts/             #   harness_rules.md = THE prompt = prompts/system.md + HARNESS RULES (scripts/sync_prompt.sh)
│   ├── configs/             #   sampling.yaml (temp 0.2, thinking_budget 4096)
│   ├── skills/repo-ast/     #   ADK skill (repo map / grep / AST); not wired in v4 agent.yaml
│   └── sub_agents/ adapters/   # empty for now
├── src/gemma_agent/         # local Python tooling (EDA, task cards, tool checks, fast-loop config/tracing) — editable install
├── tests/                   # unit tests for src/
├── notebooks/               # 01-local-starter.ipynb, 02-scratch.py (EDA), 03-fast-loop.py (fast dev loop), 04-e4b-task.py
├── scripts/                 # check / build / sync prompt / serve llama.cpp / local eval / bench / leaderboard
│                            #   kaggle_eval*.{sh,py}: bundle eval on Kaggle (real model, vLLM) · kaggle_fast_loop* · kaggle_nav*
├── research/                # prompt research (never writes submission/)
│   ├── program.md           #   goal, score formula, no-leakage rules
│   ├── tasks/               #   dev split: train.txt + val.txt (dev set), holdout.txt, difficulty.csv
│   ├── autoprompt/          #   autoprompt loop: program.md, ideas.tsv, run_cloud.py, bundles/<name>/ (candidate bundles)
│   ├── prompt_opt/          #   GEPA prompt optimizer (optimize_prompt.py, --lint = leak + token check), DSPy demo
│   └── nav/                 #   repo-navigation research: DSPy navigator + GEPA optimizer
├── configs/                 # local-only configs (local_models.yaml → llama.cpp)
├── docs/                    # benchmarks.md, small_model_prize.md, tasks/ (per-task notes), diagrams/
├── .claude/agents/          # project agents (prompt-compressor)
├── reference/               # OTHER people's Kaggle notebooks — read-only, never copy
├── CLAUDE.md                # mandatory repo rules
├── Makefile  pyproject.toml  .env.example
└── data/ harness_wheels/ build/ results/   # gitignored (build/fast/<task>/ = fast-loop work dirs)
```

## Setup

```bash
cp .env.example .env          # add KAGGLE_API_TOKEN
make install                  # pip install -e '.[dev]' into .venv
make test
```

## Run one task locally

```bash
make serve                    # terminal 1: Gemma 4 31B GGUF on :8080
docker build -t swebench-sandbox:latest -f data/docker/Dockerfile.sandbox data/docker   # once
make eval TASK=fastapi_15661  # terminal 2
```

## Build for Kaggle

```bash
make build                    # check_submission.sh, then zip → build/submission.zip
```
