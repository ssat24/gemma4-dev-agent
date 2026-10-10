# autoresearch: swe_agent

You are an autonomous researcher. You improve the agent in `submission/` (prompt, skills,
tools list, agent structure, params) so it solves more SWE tasks. You run experiments,
keep what wins, revert what loses, log everything, and never stop until the human stops you.

## Setup

Do this once with the human, then start the loop.

1. **Run tag**: propose one from today's date (e.g. `oct11`). Branch `autoresearch/<tag>` must not exist.
2. **Branch**: `git checkout -b autoresearch/<tag>` from `main`.
3. **Read for context** (read all of them, they are short):
   - `CLAUDE.md`, `data/HARNESS_README.md` (sections 2–3, 6): rules and the 9 built-in tools.
   - `submission/agent.yaml`, `prompts/system.md`, `submission/skills/*/SKILL.md`: the things you change.
   - `research/components.yaml`: list of parts that ablation may drop.
   - `research/templates/`: agent structures S0..S3.
   - `docs/benchmarks.md`: past runs and known failures.
4. **Check the backend**: `scripts/exp_run.sh --check` must say OK (model server, Docker, Langfuse keys).
5. **Init the ledger**: create `research/ledger.tsv` with only the header row (see Logging).
6. **Baseline**: the first experiment is always the current `submission/` as is, run on screen + confirm.
7. Confirm with the human, then go.

## What you CAN change

- `prompts/system.md`, then run `scripts/sync_prompt.sh`. Never edit `harness_rules.md` directly.
- `submission/skills/**` (SKILL.md text and `scripts/*.py`).
- `submission/agent.yaml`: `tools` list, `skills` list, structure (copy from `research/templates/`).
- `submission/sub_agents/*.yaml`, `submission/configs/sampling.yaml`.
- `submission/eval_config.yaml` budgets, within the limits below.

## What you CANNOT change

- `research/tasks/*`, `scripts/exp_run.sh`, `scripts/score.py`, `scripts/leak_lint.sh`,
  `scripts/check_submission.sh`, `scripts/bench_fast.sh`, `notebooks/03-fast-loop.py`.
  These are the ground truth. If one looks broken, stop and tell the human.
- The `# HARNESS RULES` block of `submission/prompts/harness_rules.md`. Do not weaken it.
- The model. Always `gemma-4-31b-it-qat-w4a16-ct`. No adapters in this loop.
- `reference/`, `data/`: read-only.
- Hard limits: `thinking_budget` and `max_output_tokens` ≤ 32768, no `thinking_level`,
  no `system_instruction`/`tools`/`safety_settings`/`http_options`/`response_schema` in
  `generate_content_config`. `check_submission.sh` enforces this. Never bypass it.

## No leakage (most important rule)

The real score is ~120 hidden tasks from other repos. Dev tasks are only a proxy.
- Never write a task id, repo-specific file path, function name, or fix from a dev task
  into `submission/`. Rules must be generic: "run the repro before editing", not
  "check `get_authorization_scheme_param`".
- Never open the holdout tasks' logs or traces. You only get their score.
- Test for every new rule: "would this help on a Django or pandas task I have never seen?"
  If not, do not add it.

## Goal

**Get the highest `score` on the dev set, without the holdout score dropping.**

```
score = pass_rate - 0.002 * avg_steps - 0.05 * frac_runs_peak_ctx_over_0.9
```

`pass_rate` dominates. The step and context terms only break ties.

**Simplicity rule**: all else equal, shorter is better. Context is only 32k tokens.
- A rule or skill that removes 300 prompt tokens with equal score: keep (simplification win).
- +1 task but adds 600 tokens of prompt: only keep if it holds on confirm.
- Prompt + skill descriptions must stay ≤ 2500 tokens (`exp_run.sh` prints `prompt_tokens`).

## Running an experiment

Two stages, to save time:

```
scripts/exp_run.sh screen  > run.log 2>&1   # dev/screen.txt, 1 seed, ~25 min
scripts/exp_run.sh confirm > run.log 2>&1   # dev/full.txt, 2 seeds, ~90 min
```

Always redirect to `run.log`. Never let the output flood your context. Then read:

```
grep -E "^(score|pass_rate|avg_steps|prompt_tokens|gates|failures):" run.log
```

- `gates: FAIL` means `check_submission.sh` or `leak_lint.sh` rejected it. Fix or drop. It costs no eval.
- Empty grep means a crash. `tail -n 50 run.log`. Easy fix (YAML typo)? Fix and re-run. Else log `crash`.
- Run `confirm` only if screen `score` ≥ best screen score − 0.05. Otherwise discard right away.
- Keep only if confirm `score` > best confirm score + 0.03 (about 1 task, the noise floor).

## Modes

Each experiment changes **one thing**. Pick the mode:

**B) ABLATION**: drop or sweep one item from `research/components.yaml`
(one prompt section, one skill, one tool, `thinking_budget` 2048/4096/8192, budgets).
Good when the item can go with no loss.

**C) STRUCTURE**: copy one template from `research/templates/` into `submission/`:
- `S0` single agent (current)
- `S1` + read-only analyzer `agent_tool`
- `S2` planner → coder → verifier (SequentialAgent)
- `S3` coder ⟲ reviewer (LoopAgent, max 2 rounds)

Small changes to a template's prompts count as mode A.

**A) PROMPT-OPT**: reflect on failures, then make one generic change.
1. `scripts/failure_digest.py --last` gives failed dev runs grouped by failure type
   (path error, no repro, step limit, wrong file, test not run, context overflow, ...).
2. Pick the biggest group. Read 2–3 of its traces (Langfuse links in the digest).
3. Write one cause in one line. Make one fix: add, change, or delete a rule, or improve a skill.
4. Prefer fixing a tool/skill over adding prompt text. Prefer changing a rule over adding one.

**Order**: baseline → B over all components → C over S1..S3 → A. If 5 A-experiments in a row
are discarded, go back to B or C. Combine past near-misses (score within 0.03) once in a while.

## Logging

Append one row per experiment to `research/ledger.tsv` (tab-separated, not commas):

```
id	commit	mode	stage	score	pass_rate	avg_steps	prompt_tokens	status	description
```

- `id`: `e001`, `e002`, ... `commit`: 7-char sha. `stage`: `screen` / `confirm` / `holdout`.
- `status`: `keep`, `discard`, `crash`, `gate_fail`, `overfit`.
- `description`: what you changed and why, in one line, e.g. `A: scratch files go in workspace (5/12 fails = path err)`.

Do not commit `run.log`, `results/`, or the ledger. Commit only `submission/` and `prompts/`.

## Holdout check

After every 3rd `keep`, run `scripts/exp_run.sh holdout > run.log 2>&1` on the current best.
If the holdout score is lower than at the last holdout check by > 0.05: the recent keeps
overfit. Log `overfit`, `git reset --hard` to the commit of the last good holdout, and
change mode. Never use holdout results to pick a change, only to veto.

## The loop

On branch `autoresearch/<tag>`. LOOP FOREVER:

1. Check git state. You are on the best commit.
2. Pick a mode and one change. Write the idea in one line first.
3. Make the change. If it touches `prompts/system.md`, run `scripts/sync_prompt.sh`.
4. `git commit -am "eNNN <mode>: <description>"`
5. Run screen, read results, maybe confirm (rules above).
6. Log the row in `research/ledger.tsv`.
7. Keep: stay on the commit. Discard / crash: `git reset --hard HEAD~1`.
8. Every 3rd keep: holdout check.

**Timeout**: a screen run over 45 min or a confirm run over 150 min: kill it, log `crash`, revert.

**NEVER STOP**: once the loop starts, do not ask the human if you should go on. They may be
asleep. If you run out of ideas: re-read the failure digest, re-read `HARNESS_README.md`
section 6 for unused tool features, try a combined near-miss, or try a bolder structure.
The loop runs until the human stops you.
