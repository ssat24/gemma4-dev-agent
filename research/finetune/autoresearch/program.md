# Fine-tune autoresearch (Karpathy-style) for E4B LoRA

Human edits ONLY this file. The agent edits ONLY `train.py`. `prepare.py` and `data/` are fixed.
Idea: fixed small budget per run, one number to beat, keep or revert by git. Loop until stopped.

## Metric
- Fast loop: `val_loss` on `research/finetune/data/valid.jsonl` (lower is better). Fixed ITERS budget (see train.py).
- Truth (rare, human triggered): pass count on `research/agent_eval/benchmark/eval_split.json` via run_local / kaggle_eval.
  Val loss is only a proxy. A big val-loss win that does not move pass count is NOT a win.

## Loop
1. Read `results.tsv` (history) and `train.py`. Pick ONE change (lr, rank, num_layers, batch, mask-prompt, data mix, seq len).
2. Edit `train.py`, `git commit -am "<idea>"`.
3. `bash research/finetune/autoresearch/run.sh "<idea>"` (log goes to run.log, one row appended to results.tsv).
4. `val_loss` < best so far -> keep the commit. Else `git reset --hard HEAD~1`. Crash -> fix once, else revert.
5. Never edit prepare.py, the valid set, or the metric. Serial only (laptop overheats).

## Rules
- Mac MLX only here. Adapter is MLX format = experiment only; the submission adapter is re-trained with Unsloth/PEFT (rank <= 128).
- Model = Gemma 4 E4B only. No task text from `data/tasks.jsonl` in training data (see prepare.py overlap filter).
- Stop when 10 runs in a row give < 1% gain, then run the truth eval on the best adapter.
