# Repo rules (MANDATORY)

Competition ended 2026-12-02 (143/7142, silver). Repo is now a public archive of the approach; Kaggle-submission rules below are kept as history.

## 0. Reply style
- ALWAYS caveman mode (level: full) from first reply of every session. Drop only if user says "stop caveman" or "normal mode".
- Drop articles/filler/pleasantries. Short bullets, plain words. Code, commands, paths, errors stay exact.

Source of truth: `data/HARNESS_README.md`, except where the newer Kaggle rules page (`kaggle competitions pages gemma-4-developer-agent list gemma-4-developer-agent --content --page-name "Model Selection, Budget, and Harness Rules"`) differs: then the Kaggle page wins. Fix this file when they conflict.
Plain-words summary of both: `docs/competition-rules.md` section 11 (top `README.md` = project overview).

## 1. Submission rules (checked by `automl/tools/check_bundle.sh <bundle_dir>`)
- Declarative only: YAML + `.md/.txt` prompts + `.json/.safetensors` adapters. No Python entrypoints.
  `.py` allowed ONLY as ADK skill scripts: `skills/<name>/scripts/*.py` (run in the sandbox via `run_skill_script`).
- Exactly one root config: `agent.yaml` (`submission/agent.yaml` for the promoted bundle).
- Every agent uses ONE base model, one of (Kaggle rules page, 2026-10-30): `gemma-4-31b-it-qat-w4a16-ct`, `gemma-4-12b-it-qat-w4a16-ct`, `gemma-4-e4b-it-qat-w4a16-ct`, `gemma-4-e2b-it-qat-w4a16-ct`. Current track + alias: `MODEL:` in `automl/program.md`.
- LoRA via `adapter:` (rank ≤ 128). Fine-tuning ACTIVE (human go 2026-11-16) for E4B only: Unsloth on Kaggle GPU, code in `automl/finetune/` (`convert_smith.py`, `kaggle/train_e4b.py`). Main 31B bundle ships NO `adapters/`. An adapter goes into a bundle only after a vLLM check on `-qat-w4a16-ct` (thinking non-empty, tool calls parse). Training targets must keep reasoning text (adapters trained without it silence thinking).
- Limits (rules): 12 h total for all ~120 tasks (incl. sandbox setup), 1 Kaggle submission per day, 2 final picks. 3 of our 4 submissions failed with "exceeded the allowed runtime" (refs 57044794, 57666328, 57732806).
- `max_output_tokens` and `thinking_budget` ≤ 32768. Default target: `thinking_budget: 4096`, `max_output_tokens: 16384`.
- Use `include_thoughts: true` + `thinking_budget`. Never `thinking_level`.
- Never set `system_instruction`, `http_options`, `safety_settings`, `response_schema`, `tools` in `generate_content_config`.
- No symlinks. No `!include` that resolves outside the bundle root, no absolute `!include` paths. `..` inside the root is fine (the official sample uses `!include ../prompts/analyzer.md`). Total size < 3 GiB.
- No mandatory `harness_rules.md` block. Checked 2026-11-09: not required by `HARNESS_README.md`, the Kaggle rules page, the dataset page, or the sample submission. The system prompt is `prompts/system.md` (plus other `prompts/*.md`).
- `eval_config.yaml`: required in our bundles. Never copy the sample values (1 min / 10 calls / 60 s). Fixed budget (human decision 2026-11-09): `max_tool_calls: 28`, `max_time_minutes: 8`. Worst case 17.0 h is an accepted risk (see `automl/program.md`); lower it there if Kaggle runs over.
- Every bundle's root prompt carries the FIXED RULES block from `automl/program.md` verbatim (budget statement, no test-file edits, no full test suite, nothing outside /workspace, no graph tools). Bundles never declare `search_similar_code`, `get_code_neighbors` or `get_code_subgraph`.

## 2. Workflow rules
- Pipeline lives in `automl/` (plan: `docs/competition-rules.md` section 10). The human edits ONLY `automl/program.md`. Everything else is agent-owned.
- A candidate = a new `automl/versions/vNNN/` (full copy of its parent bundle). Agents edit only the whitelisted files inside `vNNN/bundle/` (list in `program.md`). Never edit `automl/tools/`, `automl/split.json`, `data/`, or `program.md` (outside the auto error-log block) in a candidate.
- Validate any bundle with `automl/tools/check_bundle.sh <dir>` before running it and before promoting it.
- Promote only with the commands in `automl/program.md` ("Promotion", human only: copy to `submission/`, re-check, zip to `build/`). Kaggle submit = human only, max 1 per day.
- Before any submit: local eval on the dev and check tiers, read `results/*/logs/` and `test_outputs/`.
- Second track: Small Model Prize ($10k, E2B/E4B base model). Notes: `docs/competition-rules.md` section 4 and memory `small-model-prize`. The main `submission/` stays on 31B until a smaller model scores better on Kaggle vLLM (E4B so far: 1/8, 1/8, 1/16 vs 31B 7-8/40). Build the E4B track later by copying the pipeline and changing `MODEL:`.
- E4B bundle: `submission_e4b/` (v000 + adapter `smith`; weights gitignored, rebuild line in `automl/GUIDE.md` 10a). Check: `automl/tools/check_bundle.sh submission_e4b --model gemma-4-e4b-it-qat-w4a16-ct --allow-adapters`. Kaggle ref 59204040.
- Never put gold patches or hidden test content into prompts (no task leakage). Rules must be generic. `check_bundle.sh` greps bundles for any 30+ char line of a task `patch` / `test_patch`.

## 3. Repo safety
- `reference/` = other people's work (deleted from the working tree, still in git HEAD). Read-only. Never copy it into a bundle; ideas are fine, our own files only.
- Old dev work is in git HEAD (`git show HEAD:<path>`). Do not `git checkout` it back without asking.
- Repo is PUBLIC (owner made it public 2026-12-06). Everything committed is world-readable: before any commit, check no secrets, competition data (`data/`, task patches/tests), personal paths or weights get in.
- Never commit `.env`, `data/`, `harness_wheels/`, `results/`, `build/`, `*.safetensors`.

## 4. Dev run (Mac)
- Dev backend = Ollama Cloud `gemma4:31b` (`https://ollama.com/v1`, key `OLLAMA_API_KEY` in `~/.zshrc`). About 1.2 min per task on the easy set (measured on the old easy set; harder tasks are slower).
- `automl/models.yaml` maps the competition alias `gemma-4-31b-it-qat-w4a16-ct` to Ollama Cloud through LiteLLM's native `ollama_chat/` provider (the OpenAI-compatible endpoint runs without thinking and returns empty answers). Local only, never inside a bundle. `run_tier.sh` adds `thinking_level` to a staged copy of the bundle; the saved bundle never carries it.
- After changing anything in `data/wheels`, delete `$TMPDIR/swegemma_sp_cache_v8` (stale unpacked-wheel cache). Changes to `data/` need the human's OK and a line in `automl/CHANGES_TO_DATA.txt`.
- Run only through `automl/tools/run_tier.sh <version> <tier>` (Docker must be running). It handles three traps: `swegemma` ignores `eval_config.yaml` (budgets go in as flags), does not expand `${VARS}` in `models.yaml` (key passed as `MODEL_PROXY_API_KEY`), and the arm64 sandbox image breaks `pydantic_core` (it uses `swebench-sandbox:amd64`, build line in `docs/competition-rules.md` section 12).
- Hosted 31B is not the Kaggle W4A16 vLLM model, and minutes are not comparable across backends. Local score is a signal; Kaggle is the final check. Local llama.cpp GGUF is too slow: not used.
