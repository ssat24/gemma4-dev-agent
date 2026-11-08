# Fine-tune plan: E4B LoRA from 31B trajectories (small prize track)

## Where we are (2026-11-07)
- E4B baseline 2/7 on MLX easy set; 8 prompt/pipeline candidates all discarded. Prompt lever exhausted.
- Data on disk: 706 logged 31B runs, 213 passed, only **52 unique passing tasks**.
  Full chat traces (`trace.json`) exist only for `results/kaggle_eval` -> **11 passing tasks, 25 runs** (~0.9 MB).
  `research/finetune/build_sft_data.py` builds `research/finetune/data/{train,valid}.jsonl` from them.
- Verdict: far too little. Papers (SWE-smith, SWE-Gym; numbers from memory, unverified) used ~0.5k-5k passing
  trajectories on 32B students. No evidence found for a 4B student, so expect smaller gains.

## Research summary (sources: unsloth.ai/docs/models/gemma-4/train, mlx-lm LORA.md, arxiv 2504.21798)
- Mac: `pip install "mlx-lm[train]"`; `mlx_lm.lora --model <m> --train --data <dir> --mask-prompt --grad-checkpoint ...`.
  `--mask-prompt` trains only the LAST assistant message -> split traces into one example per assistant turn.
  MLX adapters are NOT PEFT format. Use Mac for experiments only.
- Submission needs PEFT format (`adapter_model.safetensors` + `adapter_config.json`, rank<=128): train with
  Unsloth/PEFT QLoRA on a ~24 GB GPU. Mask with response_part `<|turn>model\n`, strip leading `<bos>`.
- Match training format to serving: same Gemma 4 chat/tool template, thinking on/off same as vLLM config.
- r=16-32, LR 1e-4..2e-4, 1-2 epochs, 10% held-out TASKS, stop on rising val loss.
- UNVERIFIED: vLLM serving a LoRA on a W4A16 QAT base; Gemma 4 tool-call template details; Kaggle adapter loader. Test early.

## Plan
1. **More data (the blocker).** Re-run 31B teacher (cloud ollama, `scripts/run_set.py`) on many more tasks with
   trace saving on; keep only passing. Target >=300 passing trajectories over >=100 tasks. Task sources: local
   train split + generated SWE-smith-style tasks. No gold patches / hidden tests in prompts. ASK USER before big cloud spend.
2. **Recover traces** from `results/autoprompt` runs if logs hold full messages (currently text logs only).
3. **Format**: per-assistant-turn examples, tool calls as proper structures, drop 31B thinking text or cap it.
4. **Tiny MLX smoke test** (Mac): train on the 25 runs just to prove the pipeline, not to score.
5. **Real train** on GPU (PEFT QLoRA), save PEFT adapter.
6. **Eval**: easy set 7 tasks vs baseline 2/7 (keep rule +2) + held-out tasks; then Kaggle vLLM check.
7. **After LoRA**: rerun AutoML prompt loop on top of the adapter (shorter prompts, higher baseline).

## How it gets better
Weights fix what prompts could not: tool-call format, fewer wasted calls (20-call cap), edit-first habit.
Risk: too little data = overfit/no gain. Gate: do not train on GPU until >=300 passing trajectories.

## Benchmark (2026-11-08) -> `benchmark/BENCHMARK.md`, `benchmark/task_status.csv`
Rebuild: `python3 research/agent_eval/benchmark/build_benchmark.py`. 129 tasks grouped by who solved them:
TEACHER_SOLVED 32 (SFT source, hold out ~20% as post-tune eval), E4B_SOLVED 8 (regression check),
HARD_31B_FAILS 34 (stretch eval, never train), UNTESTED 55 (need a 31B teacher run first).

## Runbook (top to bottom, 2026-11-08)
0. Data on disk: `data/finetune_external/` (SWE-Gym SFT 491, SWE-smith tool, nebius shard 0, nexaaii sample). Eval split: `benchmark/eval_split.json` (never train).
1. Adapter-load test on Kaggle vLLM (nexaaii adapter, 1 task). Gate: LoRA loads or stop and rethink.
2. Inspect + convert external rows to our tool format, keep resolved only, drop any task in data/tasks.jsonl, drop eval_split. -> `data/train.jsonl`, bigger `valid.jsonl` (>=50 rows).
3. Baseline autoresearch run on Mac (MLX) with the converted data. First row of results.tsv = unmodified train.py.
4. Autoresearch loop overnight (~12 runs/h): one change per run, keep if val_loss drops, else git reset.
5. Truth eval of best MLX adapter on eval_split (local MLX). Gate: beats baseline 2/7 and no regression on E4B_SOLVED.
6. Re-train best config with Unsloth/PEFT on a Kaggle GPU (rank <=128) -> PEFT adapter.
7. `kaggle_eval.sh` with adapter on eval_split. Compare per group vs 1/8, 1/8, 1/16 Kaggle E4B.
8. If better: build TRACK=small submission with `adapters/`, `check_submission.sh`, submit (1 per day).
Karpathy autoresearch differences to adopt: fixed WALL-CLOCK budget per run, results.tsv columns commit/val/mem/status(keep|discard|crash)/desc,
run on branch `autoresearch/<tag>`, kill runs > 2x budget, loop without asking.
