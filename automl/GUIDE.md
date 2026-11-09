# Guide: what we built and why (read this first)

Plain words. Steering file = `automl/program.md` (the only file you edit). This file explains the whole thing.

## 1. The goal in one line
Make the Kaggle submission bundle (prompts, sampling, agent graph, sub-agents, skills) solve more hidden Python issues. No fine-tune yet. Fix the baseline first.

## 2. The big picture

```
 YOU                          MAIN CLAUDE (orchestrator)                 SUB-AGENTS
  |                                   |
  | edit program.md                   | reads program.md, ERROR_LOG,        proposer (Opus)  -> 1 idea
  | (rules, ideas,  ───────────────>  | results.tsv, failures.tsv           builder  (Sonnet)-> versions/vNNN
  |  MIN_GAIN)                        | decides KEEP / DISCARD              runner   (Haiku) -> run + score
  |                                   | asks Laya (advisory)
  | Kaggle submit = YOU only          | writes results.tsv, ERROR_LOG
  v                                   v
 Kaggle score                    best bundle = automl/versions/<best>/bundle
```

## 3. One experiment (the loop)

```
 pick ONE idea ──> build versions/vNNN ──> check_bundle ──> SMOKE (3 tasks)
      ^                                                          |  must give patches
      |                                                          v
      |                                              STAGE TIER (dev1 / dev2 / dev)
      |                                                          |
      |                                                  score.py: pass + failure tags
      |                                                          |
      |                                       wins - losses >= MIN_GAIN ?  gates ok ?
      |                                          |                          |
      |                                         yes -> check tier (30)     no -> DISCARD
      |                                          |                          |
      |                                  net >= 0 -> KEEP (new best)        |
      └──────────── refresh ERROR_LOG, review failures every 5 runs <──────┘
```
- While the runner tests vN, the proposer and builder already prepare vN+1 (runs are serial, thinking is not).
- Never stops until you stop it. Kaggle submit and promotion never run on their own.

## 4. What the agent may change (levers)

| Lever | What | Example |
|---|---|---|
| L1 | prompts | edit-first rule, restate the issue |
| L2 | sampling, thinking | temperature, thinking_budget |
| L3 | limits | timeout per command, max turns |
| L4 | agent graph | Sequential / Loop agents, tool list |
| L5 | sub-agents | locator, verifier, reviewer |
| L6 | skills | helper scripts, checklists |

## 5. Rules that never change (FIXED RULES)
- 28 tool calls and 8 minutes per task. Then the working tree is graded as is. No edit = zero.
- Never touch test files. Never run the full suite. Never leave `/workspace`. No graph tools.
- Same block sits in every bundle prompt; `check_bundle.sh` enforces it.
- Accepted risk: worst case 17 h vs the 12 h Kaggle limit. First Kaggle submit shows the truth.

## 6. Data (frozen in `split.json`)

```
 129 public tasks ──> smoke 3 ⊂ dev 24 | check 30 | reserve 75
                       tune here ^        confirm      final full run only
```
Easy first: stage 1 `dev1` (14 easy) -> stage 2 `dev2` (22) -> stage 3 `dev` (24). Advance at ~70% pass or after 6 experiments with no KEEP.

## 7. Failure tags (why a task failed)

| Tag | Meaning |
|---|---|
| `env_blocked` | test needs a package missing from the offline wheels (not the agent's fault) |
| `bad_edit` | broken edit: syntax error, collection error from our patch |
| `too_much_iteration` | ran out of calls/time, looped, or edited too late |
| `wrong_tool_selection` | broke a rule: graph tool, full suite, test file touched |
| `understanding_failure` | misread the issue: empty patch or wrong files |
| `wrong_fix` | right file, tests still fail |
| `patch_hygiene` | (secondary) scratch or config files in the patch |

Every failed task id + tag is saved (`automl/failures.tsv`). Every 5 experiments: group by tag, the biggest tag is the **focus**, the next 3 experiments attack it.

## 8. Keep rule
- Count per task: pass in the majority of runs.
- KEEP if `wins - losses >= MIN_GAIN` + gates + check tier net >= 0. Small tie with a simpler bundle also KEEP.
- `MIN_GAIN` comes from the baseline noise (3 runs of v000, flip rate).

## 9. Where to look

| Want | Open |
|---|---|
| steer | `automl/program.md` (ideas table, MIN_GAIN, rules) |
| scores per version | `automl/results.tsv` (Excel) / `automl/scoreboard/*.csv` |
| why a task failed | `automl/failures.tsv`, Langfuse (env `autoresearch`, filter by tag) |
| one proposal's fate | `automl/proposals.md` |
| a version | `automl/versions/vNNN/` (bundle + meta.json) |
| rules in plain words | `README.md` §11-12 |
| long lookups | `automl/REFERENCE.md` |

## 10. What happened so far (2026-11-09)

```
 setup ──> baseline v000 on dev (24):  run1 7/24   run2 5/24   (flip: 2 tasks)
              │
              ├─ found: 6 fastapi tasks need inline_snapshot/dirty_equals ──> wheels added (you approved)
              ├─ tags fixed: env_blocked is now per task; own-patch collection errors = bad_edit
              └─ now: re-run those 6 tasks ──> baseline run 3 ──> set MIN_GAIN ──> loop starts
```
Ideas queued (see program.md idea list): edit-first rule, issue restating, py_compile after edit, thinking/temperature tweaks, locator / verifier / reviewer sub-agents, skills, and **SUB-ROUTE** (fixed prompt, a tool-free `briefer` stage picks a task-type playbook; costs 0 of the 28 calls).

## 10b. Did the ideas help? (auto-updated after every experiment)
`#` = passed tasks on the dev tier. UP/DOWN/SAME = change vs the best so far. keep = new best.

<!-- PROGRESS:BEGIN (auto-written by tools/progress.py; do not edit) -->
```
version  dev pass                        check   min  status   lever  vs best   idea
----------------------------------------------------------------------------------------------------
v000     #######.................  7/24  -       1.9  keep     -         -      baseline: stable passes of 3 runs (7/24; 5 tasks env_blocked
v001     #####...................  3/14  -       1.4  discard  L1     DOWN -1   TOOLFMT: rule 'native calls only, one per turn, no repeats' 
v002     #######.................  4/14  -       2.4  discard  L1     SAME +0   EDITCHECK: re-read on not-found, py_compile, real newlines (
v003     #######.................  4/14  -       2.4  discard  L1     SAME +0   SIBLING1: copy names/messages from closest similar code (sta

best so far: v000 (7/24 on dev)   experiments: 4   keep: 1   discard: 3   crash: 0
path of the best: v000(7/24)
```
<!-- PROGRESS:END -->

## 11. Honest limits
- Local = hosted 31B, not Kaggle's quantized vLLM. Local scores compare versions with each other; Kaggle decides.
- Dev has only 24 tasks and the model is noisy; that is why `MIN_GAIN` exists.
- Hidden tasks are private repos: rules must stay generic (no task ids, no repo names in bundles).
