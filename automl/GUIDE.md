# Guide: what we built and why (read this first)

> Competition ended 2026-12-02. Final: 143rd of 7142 teams, silver medal. Final bundle = v000 (`submission/`). This guide is kept as the record of the loop.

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
| rules in plain words | `docs/competition-rules.md` §11-12 |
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

## 10a. Update log (newest first; kept current while work goes on)

**2026-12-01**
- **Small-model submit (human request):** E4B + LoRA `smith` (r16, 477-example SFT, passed Kaggle vLLM format check 2026-11-18). Bundle `submission_e4b/` = v000 prompt/sampling/eval_config + `model: gemma-4-e4b-it-qat-w4a16-ct`, `adapter: smith`. `check_bundle.sh --model gemma-4-e4b-it-qat-w4a16-ct --allow-adapters` = OK. Zip `build/e4b_smith_v1/submission.zip` (sha256 52561b9e...64a69a4, 140 MB). Kaggle ref **59204040**. No local resolve test (no E4B backend locally). `submission/` stays 31B v000 (0.17).
- Weights not in git (`*.safetensors` ignored). Rebuild: `cp build/finetune/adapters/e4b_smith_v1/adapter_model.safetensors submission_e4b/adapters/smith/` (or Kaggle dataset `gemma4-e4b-adapter-smith-v1`).
- Planned final picks: v000 (0.17) + E4B `smith`.

**2026-11-10**
- **Kaggle result:** v000 baseline (submission 58159526) = **0.17** public score. Best ever. Old best was 0.05; 3 earlier runs hit "exceeded the allowed runtime". So the 28 calls / 8 min budget fits.
- Local v000 was 7/24 on dev. Kaggle 0.17 is the only real calibration point we have.
- v001-v003 (prompt additions) all net 0 or worse. Lesson: adding prompt words does not help. Next try = delete things.
- **New idea: v004 NOWRITE** (lever L4). Remove the `write_file` and `get_status` tools. Remove "or `write_file`" from the prompt.
  - Why: in v000 logs 139 of 146 `write_file` calls were scratch scripts (`repro.py`, `verify_*.py`). They burn calls, tokens, and wall time. Kaggle is ~3x slower than local, so slow passes likely die at the 8 min cap.
  - Risk: tasks needing a new source file must use a heredoc. Model may still call the missing tool.
  - Keep rule: net >= 0 vs v000 on dev1 (4/14) AND minutes or calls <= 0.85x v000.
  - Status: built and `check_bundle.sh` = OK (diff vs v000 = 2 tool lines + 1 prompt word, nothing else).
  - First smoke (2026-11-10) failed with `403`: Ollama billing was past due. Not a bundle fault; not counted.
  - 2026-11-11: Ollama works again. Smoke on v004 = **1/3 resolved**, 2 non-empty patches, no errors (gate passed). Ran 3 tasks at once.
  - **New tooling:** `CONCURRENCY=N` env var in `run_tier.sh` (default 1) runs N tasks in parallel. Also `DEV_BACKEND=gemini` (uses `automl/models_gemini.yaml`) as a fallback if Ollama breaks again. Mac sleep is blocked with `caffeinate` around each run.
  - Caution: parallel runs may make per-task minutes longer (shared CPU/network), so compare minutes only with care. v000's 1.9 min came from serial runs. Pass counts stay fair.
  - **v004 dev1 result (concurrency 4): 1/14** (only requests_7315). v000 stable on the same tasks = 4/14 (requests_7315, rich_3882, rich_3894, rich_3905).
    - 5 fastapi tasks: env error (`Router.__init__() got an unexpected keyword 'on_startup'`, starlette vs fastapi). Same in v000. Not the bundle.
    - 3 rich tasks flipped pass -> fail. Seen in logs: wrong fixes, a confused edit loop, a text-form tool call leak. No `write_file` call was attempted, so the missing tool is not the cause.
    - Mean 3.0 min (v000 1.9, serial). 2 tasks hit the 8 min limit.
    - Under the keep rule this is net -3 = DISCARD. **But** concurrency 4 is a confound (shared load, 8 min limit hit on 2 tasks).
  - **Control done:** v000 on dev1 at concurrency 4 = **4/14** (same 4 tasks, 1.8 min, 0 time stops, 0 empty patches). So concurrency is NOT the problem. v004 vs v000 under equal conditions: 1/14 vs 4/14, 5 vs 0 empty patches, 2 vs 0 time-limit stops, 4.9M vs 2.6M tokens.
  - **Verdict: v004 NOWRITE = DISCARD (net -3).** Laya was undecided (0.53); the numbers rule. Removing `write_file` did not save time; it made the model flail more.
  - Lesson so far: prompt additions (v001-v003) net 0, tool removal (v004) net -3. v000 stays best and stays the Kaggle bundle (0.17).
  - Side find: the 5-7 fastapi dev1 tasks fail on an env error for every version (starlette/fastapi `on_startup`). They are wasted capacity. Worth a human look at the wheels (needs your OK; changes to `data/` are human-only).
- Honest note: 0.17 is one run on ~120 tasks. A +0.01-0.03 gain is inside Kaggle noise. Local numbers cannot prove it.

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
v004     ##......................  1/14  -       3.0  discard  L4     DOWN -3   NOWRITE: removed write_file+get_status tools (stage 1 dev1; 

best so far: v000 (7/24 on dev)   experiments: 5   keep: 1   discard: 4   crash: 0
path of the best: v000(7/24)
```
<!-- PROGRESS:END -->

## 11. Honest limits
- Local = hosted 31B, not Kaggle's quantized vLLM. Local scores compare versions with each other; Kaggle decides.
- Dev has only 24 tasks and the model is noisy; that is why `MIN_GAIN` exists.
- Hidden tasks are private repos: rules must stay generic (no task ids, no repo names in bundles).
