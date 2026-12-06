# Gemma 4 Developer Agent

A config-only coding agent (Google ADK + Gemma 4) for the Kaggle competition
[Google - The Gemma 4 Developer Agent](https://www.kaggle.com/competitions/gemma-4-developer-agent).
It reads a GitHub issue, edits a Python repo in a sandbox, and returns a patch. The patch is scored by hidden tests, the same way as SWE-Bench.

**Result: 143rd of 7142 teams (top 2%), Kaggle Competition Silver Medal (awarded 2026-12-03).**

<p align="center">
  <a href="docs/certificates/kaggle-gemma4-developer-agent-silver-medal.png">
    <img src="docs/certificates/kaggle-gemma4-developer-agent-silver-medal.png" alt="Kaggle Certificate of Achievement: Silver Medalist, 143rd of 7142 teams, Google - The Gemma 4 Developer Agent Competition" width="640">
  </a>
</p>

## How it works
- **No Python agent code.** A submission is a bundle of YAML and markdown (`agent.yaml`, prompts, sampling config, budgets). Kaggle compiles it into an ADK agent that runs on `gemma-4-31b-it-qat-w4a16-ct` (vLLM, 4x L4).
- **Final bundle** ([`submission/`](submission/)): one `LlmAgent` with 6 tools (`run_command`, `read_file`, `edit_file`, `write_file`, `get_status`, `submit_patch`). It has a short system prompt and a fixed budget of 28 tool calls and 8 minutes per task.
- **Main lesson: runtime is what counts.** 3 of the first 4 submissions failed with "exceeded the allowed runtime" (12 h cap for ~120 tasks). Cutting to 28 calls and 8 min took the public score from 0.05 to **0.17**.
- **Autoresearch loop** ([`automl/`](automl/)): agents propose one idea, build a new version (`automl/versions/vNNN/`), validate it, run it on a fixed local task split, tag each failure, and keep it or drop it. Versions v001-v011 (prompt habits, tool removal, a two-agent briefer/solver pipeline, a patch-check skill) gave no net gain over the v000 baseline. The lab reports those negative results as they are.
- **Small-model track** ([`submission_e4b/`](submission_e4b/)): `gemma-4-e4b-it-qat-w4a16-ct` + a rank-16 LoRA (`smith`). It was trained with Unsloth on a Kaggle GPU and checked on vLLM before submitting ([`automl/finetune/`](automl/finetune/)).

## Repo layout
```
.
├── README.md                 this page
├── docs/
│   ├── certificates/         Kaggle certificate of achievement
│   └── competition-rules.md  competition + harness rules in plain words (sections 1-12)
├── submission/               final promoted bundle (31B, v000)
├── submission_e4b/           small-model bundle (E4B + LoRA config; weights not in git)
├── submissions/              every Kaggle submission, rebuilt from git, with results
├── automl/
│   ├── program.md            steering file for the research loop (human-edited)
│   ├── GUIDE.md              what was built and why (read first)
│   ├── REFERENCE.md          lever catalogue, proposer prompt, output formats
│   ├── base/                 starting bundle
│   ├── versions/vNNN/        one folder per experiment (bundle + meta.json)
│   ├── tools/                check_bundle.sh, run_tier.sh, score.py (+ tests)
│   ├── benchmark/            tag-balanced local benchmark
│   ├── designs/              design notes for larger ideas
│   ├── gepa/                 GEPA optimiser for the system prompt
│   ├── shim/                 local OpenAI -> Ollama proxy that keeps tool calls in history
│   ├── finetune/             E4B LoRA: data conversion, Kaggle training, vLLM checks
│   └── lab/                  single-notebook experiment lab
├── .claude/agents/           proposer / builder / runner agent definitions
└── CLAUDE.md                 rules for coding agents working in this repo
```

## Quick start
Needs the competition data and harness wheels from Kaggle (not in this repo), Docker, and an Ollama Cloud key for the dev backend.

```bash
cp .env.example .env                                  # fill in keys
# put the Kaggle data in data/ (tasks.jsonl, snapshots/, wheels/, docker/)
docker build --platform linux/amd64 -t swebench-sandbox:amd64 \
  -f data/docker/Dockerfile.sandbox data/docker       # x86 image (arm64 breaks pydantic_core)

automl/tools/check_bundle.sh submission               # validate a bundle against the rules
automl/tools/run_tier.sh v000 smoke                   # 3-task local smoke run
automl/tools/run_tier.sh v000 dev                     # dev tier, scored by score.py
```

Local runs use hosted `gemma4:31b`, not Kaggle's quantized vLLM model. Local scores compare versions with each other. Kaggle gives the real number. Details: [`automl/GUIDE.md`](automl/GUIDE.md) and [`docs/competition-rules.md`](docs/competition-rules.md) sections 11-12.

## Submissions
| # | Bundle | Budget | Kaggle result |
|---|---|---|---|
| 1 | v1 single agent | 100 calls / 60 min | exceeded runtime |
| 2 | v3 + repo-AST skill | 100 / 60 | 0.05 |
| 3 | (not committed) | unknown | exceeded runtime |
| 4 | v2 sequential pipeline | 40 / 10 | exceeded runtime |
| 5 | **v000 autoresearch baseline** | **28 / 8** | **0.17** (final 31B bundle) |
| 6 | E4B + LoRA `smith` | 28 / 8 | small-model track |

Full table with Kaggle refs and commits: [`submissions/README.md`](submissions/README.md).

## Notes
- No competition data, task patches, hidden tests, or model weights are in this repo. `check_bundle.sh` blocks task-patch text from getting into bundles.
- Bundles follow the official harness rules: declarative files only, one base model, `thinking_budget` ≤ 32768, and no `system_instruction` / `tools` in `generate_content_config`.
