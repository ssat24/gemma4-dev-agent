# Fine-tune plan: E4B LoRA from 31B trajectories (small prize track)

## Where we are (2026-11-07)
- E4B baseline 2/7 on MLX easy set; 8 prompt/pipeline candidates all discarded. Prompt lever exhausted.
- Data on disk: 706 logged 31B runs, 213 passed, only **52 unique passing tasks**.
  Full chat traces (`trace.json`) exist only for `results/kaggle_eval` -> **11 passing tasks, 25 runs** (~0.9 MB).
  `scripts/build_sft_data.py` builds `research/finetune/data/{train,valid}.jsonl` from them.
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
