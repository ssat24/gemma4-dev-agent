# autoprompt: tune the agent bundle (prompt + config) like ConnectomeML autoresearch

Adapted from `~/Projects/dev_open/ConnectomeML/autoresearch/program.md` (itself from karpathy/autoresearch).
The main session is the researcher: one small change per run, fixed-budget eval, keep only what beats
the noise, revert the rest, write down why. Never submits to Kaggle (1/day, the human decides).

## What is tuned (the "train.py" here)

A **bundle** = one directory in `research/autoprompt/bundles/<name>/`, same layout as `submission/`:
`agent.yaml`, `eval_config.yaml`, `configs/sampling.yaml`, `prompts/*.md`.
Each run = copy the current best bundle, change ONE thing, eval. Two lanes:

- **Config lane** (no debate): budgets (`max_tool_calls`, `max_time_minutes`, `timeout_seconds`, `max_turns`),
  sampling (`temperature`, `max_output_tokens`, `thinking_budget`), tool list, skill on/off.
- **Prompt lane**: one rule added / removed / reworded, call-plan numbers, step order, prompt length.
  Own words only. Generic only: no file, function, repo or fix names from any task (no leakage).

## Eval (cloud only: nothing runs a model locally)

`scripts/kaggle_eval.sh <bundle_dir> 31b|e4b [splits]` runs the bundle with the REAL competition model
on Kaggle vLLM (fast loop = same tools, task prompt and limits as the harness), grades with the hidden
tests, writes `results/kaggle_eval/<model>_<bundle>_<ts>/results.jsonl` + a table.

- **Search set** = `train` (20 tasks, `research/nav/data/train.jsonl`). **Pick set** = `val` (20).
  **Holdout** (20) = human only, final check.
- Primary score = tasks passed / 20. Secondary: tasks with an empty patch, mean calls, mean minutes,
  tasks that hit the time cap.
- **12-hour rule**: projected full-run hours = 120 × (mean minutes + 0.5) / 60 must stay < 10.5 h.
  A bundle over this is `invalid` even if it scores more (the real run would error).

## Thresholds (noise)

Pass/fail on 20 tasks: one draw varies by about ±1.5 tasks (public notebooks re-submitting the same files).

- delta >= +2 tasks on train AND not worse on val: **keep**.
- +1 task: **weak**. Keep only if val also gains or it is a free simplification (shorter prompt, fewer tools).
- <= 0: **revert**.
- Equal score with a shorter prompt / fewer tools / lower time: keep (simplicity).

## Quota guard

Kaggle GPU = 30 h/week. Log every kernel in `research/autoprompt/kaggle.tsv`
(`date run bundle model splits kernel minutes passed`). Stop launching at 25 h in 7 days and tell the human.
Prefer E4B for screening (smaller, faster); confirm a win on 31B. Batch train+val in one kernel when picking.

## Logs

- `research/autoprompt/results.tsv` (tab-separated):
  `run	bundle	model	split	passed	n	empty	calls	minutes	proj_h	status	description`
- `research/autoprompt/STORY.md`: one chapter per run: Why / What changed / Result / Decision / Learned.
- `research/autoprompt/ideas.tsv`: idea ledger (id, lane, idea, evidence, status, delta).

## Submission readiness (never automatic upload)

Best bundle per model → `submission/` (31B) and `TRACK=small scripts/build_submission.sh` (E4B):
`prompts/system.md` + `scripts/sync_prompt.sh`, `eval_config.yaml`, `configs/sampling.yaml`, `agent.yaml` tools.
Must pass `scripts/check_submission.sh`. Write a "Waiting for you" entry at the top of STORY.md with numbers.

## Repo rules that still hold

CLAUDE.md: declarative bundle only, `harness_rules.md` `!include`-d (ablations without it are evidence for
the human, not shipped), no task leakage, `reference/` read-only, never commit `results/`, `build/`, `data/`.
