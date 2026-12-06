# Gemma 4 Developer Agent

**143rd of 7142 teams (top 2%) · Kaggle Competition Silver Medal**, for
[Google - The Gemma 4 Developer Agent](https://www.kaggle.com/competitions/gemma-4-developer-agent) (ended 2026-12-02).

## What we did
The task: build an agent that reads a GitHub issue, edits a Python repo in an offline sandbox, and returns a patch. Hidden tests score the patch, the same way as SWE-Bench. There were ~120 tasks from private repos, all running on `gemma-4-31b-it-qat-w4a16-ct` (vLLM, 4x L4), with a **12-hour cap for the whole run**.

Kaggle accepts only a **config bundle** (YAML + markdown prompts, optional LoRA adapters and skill scripts). It compiles the bundle into a Google ADK agent, so the work is all agent design, prompting and budgets.

1. **Rich pipelines first (Oct).** We tried a single agent with 100 calls / 60 min, then a repo-AST skill, then a multi-agent pipeline in the style of aider (repo mapper → architect → editor → verifier). The pipeline solved 17/40 locally, but 3 of the first 4 Kaggle runs failed with *"exceeded the allowed runtime"*. The one run that finished scored **0.05**.
2. **Find the real limit.** 12 h / ~120 tasks ≈ 6 min per task, and Kaggle's vLLM is ~3x slower than our dev backend. The constraint was wall-clock time, not intelligence.
3. **Reset to a lean baseline (v000).** One `LlmAgent`, 6 tools (no graph tools), a short "edit fast, test one file, submit" prompt, a hard **28 tool calls / 8 min** budget, `thinking_budget: 4096`, temperature 0.2. Score: **0.17**, our best, about 3x the old one. It became the final 31B bundle.
4. **Autoresearch loop to improve on it.** Agents propose one idea, build `automl/versions/vNNN`, validate it against the rules, run it on a frozen local split, tag each failure (`bad_edit`, `wrong_fix`, `too_much_iteration`, …), then keep it or drop it against a measured noise floor. 11 ideas were tested: tool-format rules, edit checks, issue restating, edit-early limits, fewer tools, lower thinking, temperature 0, a two-agent briefer/solver, a patch-check skill. **None beat v000.** Adding prompt text was neutral, and removing tools hurt (−3).
5. **Small-model track.** We fine-tuned `gemma-4-e4b-it-qat-w4a16-ct` with a rank-16 LoRA (`smith`, 477 SWE-smith trajectories converted to our 6-tool format, Unsloth on Kaggle GPU). On the competition's own vLLM on 4x L4 we checked that thinking stays on and tool calls parse. It was submitted for the small-model track.

**Lessons:** under a hard global time cap, budget fit matters more than agent cleverness. A small, fast agent that always leaves an edit beats a careful one that times out. Measure the noise before trusting a local gain.

<p align="center">
  <a href="docs/certificates/kaggle-gemma4-developer-agent-silver-medal.png">
    <img src="docs/certificates/kaggle-gemma4-developer-agent-silver-medal.png" alt="Kaggle Certificate of Achievement: Silver Medalist, 143rd of 7142 teams, Google - The Gemma 4 Developer Agent Competition" width="640">
  </a>
</p>

## Submissions
| # | Bundle | Budget | Kaggle result |
|---|---|---|---|
| 1 | single agent | 100 calls / 60 min | exceeded runtime |
| 2 | + repo-AST skill | 100 / 60 | 0.05 |
| 3 | (not committed) | unknown | exceeded runtime |
| 4 | sequential pipeline (mapper → architect → editor → verifier) | 40 / 10 | exceeded runtime |
| 5 | **v000 lean baseline** | **28 / 8** | **0.17**, final 31B pick |
| 6 | E4B + LoRA `smith` | 28 / 8 | small-model track |

Every bundle, with Kaggle refs and commits: [`submissions/`](submissions/).

## Repo layout
```
submission/          final bundle (31B, v000): agent.yaml, prompt, sampling, budgets
submission_e4b/      small-model bundle (E4B + LoRA config; weights not in git)
submissions/         every Kaggle submission, rebuilt from git
automl/
  GUIDE.md           how the research loop works (read first)
  program.md         loop steering file: rules, idea queue, keep rule, run log
  proposals.md       every idea tried and why it was dropped
  versions/vNNN/     one folder per experiment (bundle + meta.json)
  tools/             check_bundle.sh (rule validator), run_tier.sh, score.py (+ tests)
  benchmark/         tag-balanced local benchmark
  designs/           design notes for larger ideas
  gepa/              GEPA optimiser for the system prompt
  shim/              local proxy that keeps tool calls in chat history
  finetune/          E4B LoRA: data conversion, Kaggle training, vLLM check
.claude/agents/      proposer / builder / runner agents for the loop
docs/                certificate + competition and harness rules in plain words
```

## Reproduce
Needs the competition data and harness wheels from Kaggle (not in this repo), Docker, and an Ollama Cloud key (dev backend = hosted `gemma4:31b`).
```bash
cp .env.example .env                                   # fill in keys; data goes in data/
docker build --platform linux/amd64 -t swebench-sandbox:amd64 \
  -f data/docker/Dockerfile.sandbox data/docker
automl/tools/check_bundle.sh submission                # validate a bundle
automl/tools/run_tier.sh v000 dev                      # local run, scored by score.py
```
Rules and harness details: [`docs/competition-rules.md`](docs/competition-rules.md). No competition data, task patches, hidden tests or model weights are in this repo.
