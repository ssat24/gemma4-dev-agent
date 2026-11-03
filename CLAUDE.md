# Repo rules (MANDATORY)

Source of truth: `data/HARNESS_README.md`, except where the newer Kaggle rules page (`kaggle competitions pages gemma-4-developer-agent list gemma-4-developer-agent --content --page-name "Model Selection, Budget, and Harness Rules"`) differs: then the Kaggle page wins. Fix this file when they conflict.

## 1. Submission rules (checked by `scripts/check_submission.sh`)
- Declarative only: YAML + `.md/.txt` prompts + `.json/.safetensors` adapters. No Python entrypoints.
  `.py` allowed ONLY as ADK skill scripts: `submission/skills/<name>/scripts/*.py` (run in the sandbox via `run_skill_script`).
- Exactly one root config: `submission/agent.yaml`.
- Every agent uses ONE base model, one of (Kaggle rules page, 2026-10-30): `gemma-4-31b-it-qat-w4a16-ct`, `gemma-4-12b-it-qat-w4a16-ct`, `gemma-4-e4b-it-qat-w4a16-ct`, `gemma-4-e2b-it-qat-w4a16-ct`. `check_submission.sh` TRACK=main|mid|small. LoRA via `adapter:` (rank ≤ 128, ≤ 8 adapters).
- Limits (rules): 12 h total for all ~120 tasks (incl. sandbox setup), 1 Kaggle submission per day, 2 final picks. 3 of our 4 submissions failed with "exceeded the allowed runtime" (refs 57044794, 57666328, 57732806).
- `max_output_tokens` and `thinking_budget` ≤ 32768. Default target: `thinking_budget: 4096`, `max_output_tokens: 16384`.
- Use `include_thoughts: true` + `thinking_budget`. Never `thinking_level`.
- Never set `system_instruction`, `http_options`, `safety_settings`, `response_schema`, `tools` in `generate_content_config`.
- No symlinks, no `..`/absolute `!include` paths. Total size < 3 GiB.
- `submission/prompts/harness_rules.md` MUST be `!include`-d into the root agent instruction. Do not weaken it.
- System prompt: edit `prompts/system.md` only, then `scripts/sync_prompt.sh` (writes it above the `# HARNESS RULES` block). Never hand-edit the top of `harness_rules.md`.
- `eval_config.yaml`: never copy the sample values (1 min / 10 calls). Use real budgets (e.g. 60 min, 100+ calls).

## 2. Workflow rules
- Build only with `scripts/build_submission.sh` (it runs `check_submission.sh` first and aborts on failure).
- Before any submit: run local eval on at least the target task, read `results/*/logs/` and `test_outputs/`.
- One task at a time. Current focus: `fastapi_15661` (notes: `docs/tasks/fastapi_15661.md`).
- Second track: Small Model Prize ($10k, E2B/E4B base model). Notes + checklist: `docs/small_model_prize.md`.
  E4B/E2B/12B aliases are confirmed allowed (rules page). `submission/` stays on 31B until a smaller model scores better on Kaggle vLLM (E4B so far: 1/8, 1/8, 1/16 vs 31B 7-8/40).
- Never put gold patches or hidden test content into prompts (no task leakage). Rules must be generic.

## 3. Repo safety
- `reference/` = other people's work. Read-only. Never copy it into `submission/`; ideas are fine, our own files only.
- Repo is PRIVATE. Never make it public.
- Never commit `.env`, `data/`, `harness_wheels/`, `results/`, `build/`, `*.safetensors`.

## 4. Local run (Mac, llama.cpp)
- Model = competition model only. Locally: Gemma 4 31B GGUF (`~/models/gemma4/`) via `scripts/serve_llama.sh` (32k ctx, `--jinja`).
- `configs/local_models.yaml` maps `gemma-4-31b-it-qat-w4a16-ct` → llama.cpp. Local only, never inside `submission/`.
- Run one task: `scripts/run_local_eval.sh fastapi_15661` (runs `check_submission.sh`, checks server + Docker first).
- GGUF quant ≠ competition W4A16 vLLM. Local score is a signal, not the real score.
