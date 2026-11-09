# autoresearch

This is an experiment to have the LLM do its own research.

Target: the Gemma 4 Developer Agent competition submission bundle (competition surface only, no fine-tune). This is the ONLY file a human edits. If another file disagrees with it, this file wins (except the competition rules in `README.md` section 11 and `CLAUDE.md`). Agents write only inside the ERROR_LOG block at the bottom. Long reference material (option catalogue, proposal prompt, Langfuse, output format, how to follow a run) is in `automl/REFERENCE.md`.

## Setup

1. **Run tag**: propose one from today's date (e.g. `nov9`). Branch `autoresearch/<tag>` must not exist. `git checkout -b autoresearch/<tag>` from the HEAD the human confirms.
2. **Read**: `README.md` (section 11 = official rules, 12 = our fixed rules), `CLAUDE.md`, the best bundle `automl/versions/<best>/bundle/`. Fixed, never modify: `automl/models.yaml`, `task_classes.csv`, `split.json`, `automl/tools/`.
3. **Verify**: `docker info`; image `swebench-sandbox:amd64` exists (build: `docker build --platform linux/amd64 -t swebench-sandbox:amd64 -f data/docker/Dockerfile.sandbox data/docker`; the arm64 image cannot import `pydantic_core`); `test -n "$OLLAMA_API_KEY"`; `data/tasks.jsonl`, `data/snapshots/`, `automl/split.json` exist; `tools/check_bundle.sh automl/base` says OK.
4. **Initialize**: `automl/results.tsv` with only the header row; `automl/base` copied to `automl/versions/v000/bundle/`.
5. Confirm with the human, then start the loop.

## Experimentation

Each experiment = one new **version** `automl/versions/vNNN/` (full copy of the best version plus ONE idea). It runs smoke (3 tasks, must pass) then the current stage tier, serial, on Ollama Cloud 31B. Run only through the wrapper, never a hand-typed `swegemma`:

```
automl/tools/run_tier.sh vNNN smoke      # or dev1 | dev2 | dev | check | reserve | all
```

It prints the results dir first and writes everything to `<results dir>/run.log`. It handles the traps (budgets as flags, key via `MODEL_PROXY_API_KEY`, amd64 image, staged `thinking_level`) and uploads to Langfuse.

**Backend fidelity:** local = hosted 31B via LiteLLM `ollama_chat/` (the OpenAI endpoint runs without thinking and returns empty answers). `run_tier.sh` adds `thinking_level` to a staged copy only (budget 1-2048 LOW, <= 8192 MEDIUM, above HIGH, 0 off); saved bundles never carry it. So locally a `thinking_budget` change matters only when it crosses a band; confirm on Kaggle. Local minutes compare versions with each other, not with Kaggle.

**What you CAN do:** edit the whitelisted files of the new version's `bundle/`. One idea per version.

| Lever | Files | Allowed |
|---|---|---|
| L1 prompt | `prompts/*.md` (new OK) | any text; FIXED RULES block verbatim; `system.md` <= 8,000 chars |
| L2 sampling | `configs/sampling.yaml`, per-agent `generate_content_config` | temperature 0.0-0.7, top_p 0.8-1.0, top_k >= 1, presence/frequency_penalty 0.0-1.0, seed, stop_sequences (risky), max_output_tokens 4096-16384, thinking_budget 0-8192, `include_thoughts: true` (false only with budget 0) |
| L3 limits | `eval_config.yaml` | `timeout_seconds` 30-300, `max_turns` 50-200 only |
| L4 graph | `agent.yaml` | name, description, agent_class, instruction, tools (subset of the 6 below; keep `run_command`, `read_file`, `edit_file`), sub_agents, skills, include_contents, output_key. `model` locked |
| L5 sub-agents | `sub_agents/*.yaml` | add/edit/remove; same model; same 6 tools |
| L6 skills | `skills/<name>/SKILL.md`, `resources/*`, `scripts/*.py` | frontmatter `name` = folder; scripts stdlib only, offline, Python 3.13, same budget |

The 6 tools: `run_command`, `read_file`, `edit_file`, `write_file`, `get_status`, `submit_patch`. `MODEL: gemma-4-31b-it-qat-w4a16-ct` on every agent. Every knob with notes: `REFERENCE.md` (option catalogue).

**What you CANNOT do:**
- Add `adapters/` or `adapter:` (fine-tune parked).
- Declare or mention `search_similar_code`, `get_code_neighbors`, `get_code_subgraph`.
- Change `max_tool_calls` (28) or `max_time_minutes` (8), or weaken the FIXED RULES block.
- Set `tools`, `system_instruction`, `http_options`, `safety_settings`, `response_schema`, `thinking_level` in `generate_content_config`.
- Symlinks, absolute or root-escaping `!include`, `.py` outside `skills/*/scripts/`.
- Put task ids, repo file/function names, gold patch or test text in any bundle file. Rules stay generic (hidden repos are private).
- Modify `automl/tools/`, `split.json`, `task_classes.csv`, `models.yaml`, `data/`, `reference/`, or this file outside ERROR_LOG. Install packages. Touch the harness.
- Submit to Kaggle or promote. Humans only.

### Fixed rules (human decision, 2026-11-09)

Every bundle's root prompt contains this block verbatim (`check_bundle.sh` checks it against the text between the markers). Edit the rules here only.

<!-- FIXED_RULES:BEGIN (human-owned; every bundle prompt must contain this block verbatim) -->
## FIXED RULES
- Budget: 28 tool calls and 8 minutes in total. When either runs out, the working tree is graded as it is. An edit that exists counts, even if you never call `submit_patch`. An unedited tree always scores zero.
- Never create, modify or delete test files (`test_*.py`, `*_test.py`, anything under `tests/`). This is an automatic failure.
- Never run a full test suite (bare `pytest`, `pytest .`, `unittest discover`). Always name one test file, and add `-k` when you can.
- Never look outside /workspace. All dependencies are already installed.
- Never use `search_similar_code`, `get_code_neighbors` or `get_code_subgraph`. They return nothing useful.
<!-- FIXED_RULES:END -->

Runtime risk (accepted): full cap on every task = `120 x (8 + 0.5) / 60 = 17.0 h`, over the 12 h limit. Old evidence: 40 calls / 10 min exceeded the Kaggle runtime; 20 calls / 5 min still averaged 6.35 min per task. The 28-call cap bounds time in practice. The first Kaggle submission measures the truth; if it runs over, the human lowers the budget here.

**Goal: most dev passes.** Passing ground is never given up for speed; a version that cannot finish in 12 h on Kaggle is worth nothing.

**Gates (all must pass for KEEP):**
1. `tools/check_bundle.sh <bundle>` says OK.
2. Smoke: valid run, no crash, >= 2 of 3 tasks with a non-empty patch.
3. Regression: lose at most 1 stable pass of the best on dev; at most 1 net on check.
4. Runtime watch (informational): report `max_time` and `call_cap` stops; more stops than the best needs a reason.

**Simplicity:** simpler wins ties. A small gain that adds a long prompt or sub-agent is not worth it. Equal passes with a shorter prompt, fewer sub-agents, or >= 15% fewer mean minutes or calls-before-first-edit = KEEP.

**Baseline:** run v000 on full `dev` three times, unchanged. Stable pass = passed in >= 2 of 3. Flip rate f = tasks whose outcome changed between runs. Human then sets `MIN_GAIN = max(3, ceil(f))`.
- `MIN_GAIN_S1: 3`  (stage 1, 14 tasks; set 2026-11-09 from baseline: 2 easy tasks flipped, max(3,2))
- `MIN_GAIN: 4`  (stages 2 and 3; set 2026-11-09 from baseline: 4 of 24 tasks flipped across 3 runs, max(3,4); human may change)

## Data tiers and curriculum

Frozen in `automl/split.json` (seed 20261109, disjoint, never changed by an experiment). SWE-smith is not used.

| Tier | N | Use |
|---|---|---|
| smoke | 3 (`requests_7315`, `fastapi_14459`, `rich_3506`; subset of dev) | does a bundle run at all |
| dev | 24 (16 TEACHER_SOLVED + 4 E4B_SOLVED + 4 HARD) | tune on this |
| check | 30 | real-data confirm, KEEP candidates only |
| reserve | 75 | never tuned on; full run for finalists |

Solve the easy tasks first (`difficulty` column of `task_classes.csv`; dev = easy 14, medium 8, hard 2):

| Stage | Tier | Tasks | Advance when |
|---|---|---|---|
| 1 easy | `dev1` | 14 | best passes >= 70% stably (about 10 of 14), OR 6 experiments in a row with no KEEP |
| 2 easy + medium | `dev2` | 22 | same rule (about 16 of 22) |
| 3 all | `dev` | 24 | last stage, keep going |

- Every experiment runs smoke, then the CURRENT stage tier. Stages are cumulative. `score.py compare` counts only tasks both sides ran, so a `dev1` candidate is compared with the baseline on the same 14.
- `MIN_GAIN_S1` for stage 1, `MIN_GAIN` for stages 2 and 3. The check tier runs only for KEEP candidates.
- Log every stage change in the `results.tsv` description (`stage 1 -> 2`).

## Failure tags, registry and review

`score.py show` tags every unresolved task (several tags allowed). **Primary** = first match in this order: `env_blocked`, `bad_edit`, `too_much_iteration`, `wrong_tool_selection`, `tool_format_leak`, `understanding_failure`, `wrong_fix`. `patch_hygiene` is secondary only (recorded, never primary); `tool_format_leak` is secondary too unless the patch is empty with budget left. An unedited tree (`agent_patch_size == 0`) is `too_much_iteration` if the budget ran out, else `understanding_failure`, or `env_blocked` if tests could not run.

| Tag | Meaning | Detected by | Lever hint |
|---|---|---|---|
| `env_blocked` | sandbox broke, not the agent's fault | phase-2 test log has `No module named 'X'` where X's top-level is NOT a repo root (`fastapi`, `rich`, `requests`, `httpx`, `tests`, `docs_src`, `scripts`, `conftest`, `utils`), or a broken third-party import frame, or a sandbox-version fault in the baseline code: collection `TypeError ... unexpected keyword argument 'on_startup'/'on_shutdown'` from a fastapi/starlette frame (starlette too new), or `recursive dependency involving fixture 'httpbin'` | none (fix environment; no ideas) |
| `bad_edit` | the edit is broken | `SyntaxError` / `IndentationError` in the test log, truncated tool call, patch did not apply | L1 small edits, L2 max_output_tokens |
| `too_much_iteration` | budget ran out or loop | `tool_calls >= 28`, or duration >= 95% of 8 min, or same command 3+ times, or first edit after call 14 | L1 edit-first, L3 |
| `wrong_tool_selection` | tool misuse / rule break | graph tool call, full-suite pytest, path outside `/workspace`, `pip install`, test file touched | L1 explicit rule, L4 tools list |
| `tool_format_leak` | tool call written as text, not a native call (turn wasted, nudge burnt) | `call:name{` / `<tool_call|>` in the run log or agent steps; primary only if patch empty and budget left | L1 TOOLFMT, L2 TEMP1 |
| `understanding_failure` | misread the issue | empty patch with budget left, or patch touches none of the gold files (stored as yes/no only) | L1 restate issue, L4 sub-agent |
| `patch_hygiene` (secondary) | junk in patch | scratch/repro files or config files (`conftest.py`, `pytest.ini`, `pyproject.toml`) in the patch | L1 `/tmp` rule |
| `wrong_fix` | right file, tests fail | non-empty patch, overlaps gold files, tests fail, no other primary tag | L1, L2 thinking_budget, L4 |

To add a tag: add a row, have the coder extend `score.py`, note it in the decisions log.

**Registry:** `score.py show --version vNNN` saves per-task tags in `versions/vNNN/meta.json` and rebuilds `automl/failures.tsv` (untracked): task, repo, difficulty, primary tag, all tags, version, tier, run. Langfuse carries the same tags as scores.

**Review** (every 5 experiments, at each stage change, after 3 DISCARDs in a row): `score.py failures --version <best> --focus`. It groups the best version's latest runs by tag (distinct tasks, share, easy/medium/hard, examples), names the **focus tag** (largest group, `env_blocked` excluded) and lists **persistent failures** (failed in >= 3 versions). Copy focus tag and task ids into ERROR_LOG. The next 3 experiments must target that tag (idea list column `Tag it targets`). Then review again. Focus group <= 1 task, or no change in two reviews: take the next biggest tag.
- `env_blocked` tasks: report to the human, spend no experiments.
- Tasks still `understanding_failure` or `wrong_fix` after stage 3 = the hard core: use structure (sub-agent, skill), not more prompt words.

## Logging results

After each experiment add a row to `automl/results.tsv` (tab-separated, untracked; commas break descriptions). Full detail (runs, pass ids, tags, tokens, Laya verdict) goes to `versions/vNNN/meta.json` (committed). Header, 10 columns:

```
version	commit	dev_pass	check_pass	mean_min	top_tag	kaggle	status	lever	description
```

commit = short hash; dev_pass/check_pass = `passed/n` (`0/0` on crash, `-` if check not run); mean_min on dev (0.0 on crash); top_tag = most common failure tag (`-` on crash); kaggle = human-filled score or `-`; status = `keep` | `discard` | `crash`; lever = L1..L6. Example: `v001	b2c3d4e	13/24	14/30	1.3	understanding_failure	-	keep	L1	restate the issue in 3 lines before any edit`. `score.py csv` writes `automl/scoreboard/{versions,runs,tasks,tags}.csv`. Summary format of `score.py show`: `REFERENCE.md`.

## The experiment loop

Dedicated branch (e.g. `autoresearch/nov9`). **Best** = last `keep` row in `results.tsv` (v000 at start).

LOOP FOREVER:

1. Look at state: branch, best version, ERROR_LOG, `results.tsv`, idea list.
2. Pick ONE idea (reject one that repeats a `discard` unless it cites new evidence; the planner agent may propose, template in `REFERENCE.md`). `cp -r automl/versions/<best> automl/versions/vNNN`, clear the copied run data from its `meta.json`.
3. Edit only whitelisted files in `vNNN/bundle/`. `tools/check_bundle.sh automl/versions/vNNN/bundle`; fix or drop the idea. `git commit` (`vNNN: <idea>`).
4. `tools/run_tier.sh vNNN smoke`, then the stage tier (`dev1` / `dev2` / `dev`). Do NOT tee `run.log` into your context.
5. `tools/score.py show <results_dir> --version vNNN --tier dev`.
6. No `task_results.jsonl` = crash: `tail -n 50 <results_dir>/run.log`, try a fix, give up after a few attempts.
7. Add the row to `results.tsv` (do not commit it).
8. Apply the keep rule with `tools/score.py compare`. If dev passes, run the check tier and decide again. On every KEEP ask Laya (`~/.venvs/laya/bin/python ~/.claude/tools/laya_decide.py -`, one-line summary on stdin), log the verdict, note disagreement in the description. The numbers rule.
9. KEEP: vNNN is the new best. DISCARD: best stays; the `vNNN/` folder stays as a record (no `git reset`).
10. Refresh ERROR_LOG from `score.py failures --version <best>` (max 12 rows, you are the only writer). Do the failure review when due. Run `.venv/bin/python -I automl/tools/progress.py` (redraws the ASCII progress chart in `automl/GUIDE.md`: did the idea help or not). Commit notes (never `results/`, `build/`, `results.tsv`).

**Keep rule:**
- Per task: pass if the version passed in the majority of its runs on that tier.
- wins = best fails and candidate passes; losses = reverse. Same tasks, backend, serial.
- KEEP if dev `wins - losses >= MIN_GAIN`, gates 1-3 pass, and check tier net >= 0 vs best.
- Tie: dev `0 <= wins - losses < MIN_GAIN`, gates pass, and simplicity criterion met = KEEP.
- Gain of exactly `MIN_GAIN - 1`: rerun once, then decide. Otherwise DISCARD.

**Timeout:** a dev run over 2x the baseline's wall-clock (or 3 h) is killed and discarded.

**Crashes:** dumb easy bundle error (YAML typo, failed check, missing include): fix and re-run. Fundamentally broken idea: `crash` row, move on. Infrastructure error (Docker down, Ollama 429/5xx, network): wait, retry, not counted. `env_blocked` inside tasks is not the idea's fault.

**Lever exhausted:** after 3 DISCARDs in a row on one lever, write `lever Lx exhausted` in that last row's description and move to another lever. Do not stop.

**NEVER STOP:** once the loop has begun, do NOT ask the human whether to continue. The human may be asleep. Run until manually stopped. Out of ideas: read `<results_dir>/logs/` and `test_outputs/`, attack the biggest failure tag, re-read `README.md` section 11 for unused harness behavior (nudges, `include_thoughts`, `agent_tool`, skills), combine near-misses, try radical changes (SequentialAgent pipeline, skill script, removing a sub-agent). Never run on their own: Kaggle submission and promotion.

## Promotion (human only)

A KEEP that also passes a full run (`tools/run_tier.sh vNNN all`, 129 tasks) with net >= 0 vs the previous promoted version goes on the "ready" list. The human promotes, submits (1 per day, max 1 pending) and writes the Kaggle score into the `kaggle` column. Finalists are picked by Kaggle score, not local score.

```
rsync -a --delete automl/versions/vNNN/bundle/ submission/ \
 && automl/tools/check_bundle.sh submission \
 && mkdir -p build && (cd submission && zip -r -X ../build/submission_vNNN.zip . -x '*.DS_Store') \
 && unzip -l build/submission_vNNN.zip | tail -5
```

## Roles (sub-agents in `.claude/agents/`)

| Agent | Model | Does | Returns |
|---|---|---|---|
| `automl-proposer` | Opus, read-only | reads ERROR_LOG, `results.tsv`, `failures.tsv`, best bundle; proposes ONE idea | 6 lines: IDEA_ID, LEVER, TARGET_TAG, CHANGE, WHY, RISK |
| `automl-builder` | Sonnet | builds `versions/vNNN/` from best + the idea, runs `check_bundle.sh` | files changed, size, check result |
| `automl-runner` | Haiku | smoke, then the stage tier, then `score.py show` / `compare`; never returns logs | summary block + compare line |
| main session | - | picks among proposals, keep rule, Laya, `results.tsv`, ERROR_LOG, failure review, commits, reports | - |

- Only the main session decides KEEP / DISCARD. Sub-agents never edit this file; the proposer appends nothing either: the main session writes accepted proposals to `automl/proposals.md` (agent-owned log of every proposal with its outcome). The human moves good ones into the idea list below.
- `coder` (Sonnet) repairs `tools/` and writes skill scripts when an idea needs real code.

**Pipelined loop:** runs are serial (one Docker + one backend), but thinking is not. While `automl-runner` evaluates vN, `automl-proposer` and `automl-builder` already prepare vN+1 (from the current best; if vN turns out KEEP, rebase the idea onto it or rebuild). Ideas keep flowing and evaluation never waits.

## Idea list (human-editable)

Old Kaggle reference (31B, mixed tasks): 8/40 at 6.35 min mean with 9 `max_time` stops; 7/40 at 6.46 min with 16 stops. Old ideas: `git show HEAD:research/automl_small/program.md`.

| ID | Idea | Lever | Tag it targets | Status |
|---|---|---|---|---|
| TOOLFMT | Rule: native function calls only, one per turn, never repeat a call (baseline logs: 23 of 24 show tool calls written as text, e.g. `<tool_call|>call:...`, ending the turn) | L1 | understanding_failure, too_much_iteration | testing as v001 |
| EDIT10 | Rule: first edit by tool call 10 | L1 | too_much_iteration | proposed |
| READ100 | Read windows of up to 100 lines | L1 | too_much_iteration | proposed |
| LINT1 | Syntax check (`python -m py_compile`) after each edit | L1 | bad_edit | proposed |
| LOC3 | At most 3 searches before the first edit | L1 | too_much_iteration | proposed |
| UNDERSTAND1 | Restate the issue in 3 lines (what must change, which file, which names) before any tool call | L1 | understanding_failure | proposed |
| TMP1 | Scratch scripts only in `/tmp` | L1 | patch_hygiene | proposed |
| TESTFIRST1 | Name the single closest existing test file first, run it with `-k` | L1 | wrong_tool_selection | proposed |
| THINK1 | `thinking_budget` 4096 -> 2048 | L2 | too_much_iteration | proposed |
| TEMP1 | temperature 0.2 -> 0.0 | L2 | wrong_fix | proposed |
| PEN1 | `frequency_penalty` 0.2 to stop repeating the same command | L2 | too_much_iteration | proposed |
| SEED1 | fixed `seed` for less run-to-run noise | L2 | - | proposed |
| TOK1 | `max_output_tokens` 16384 -> 8192 | L2 | bad_edit, too_much_iteration | proposed |
| ANALYZE1 | Read-only analyzer sub-agent (`read_file` only) returns file and line targets | L4/L5 | understanding_failure | proposed |
| SUB-LOC | `locator` sub-agent via `agent_tool` (`skip_summarization: true`): up to 3 file:line targets in < 10 lines | L4/L5 | understanding_failure, too_much_iteration | proposed |
| SUB-VER | `verifier` sub-agent: runs ONE named test file with `-k`, returns pass/fail plus first error in < 10 lines | L4/L5 | wrong_tool_selection, wrong_fix | proposed |
| SUB-REV | `reviewer` sub-agent before `submit_patch`: checks `git status --short` and diff for scratch, test or config files | L4/L5 | patch_hygiene | proposed |
| SUB-SEQ | `SequentialAgent` locate -> edit -> verify, own short prompts, `output_key` hand-over | L4/L5 | understanding_failure, wrong_fix | proposed |
| SUB-LOOP | `LoopAgent` edit -> targeted test, `max_iterations` 3 (28-call budget still binds) | L4/L5 | wrong_fix | proposed |
| SUB-CLEAN | `include_contents: none` for locator and verifier | L4/L5 | too_much_iteration | proposed |
| SUB-TEMP | per-agent sampling: locator temperature 0.0, editor 0.2 | L2/L4 | wrong_fix | proposed |
| V2LITE | 3-stage `SequentialAgent` locator -> tool-less planner -> editor, <= 23 of 28 calls, target 4-5 min. Design and gate: `automl/designs/V2-LITE.md` (from old submission #4, `submissions/04_57732806_v2_aider-sequential/`). Highest risk (3 serial stages, 32k context, nudge restart): keep only if mean_min <= v000 x 1.15 and no extra max_time stops | L4/L5 | understanding_failure, wrong_fix | proposed (queued 4th) |
| PLAN0 | 2-stage: tool-less `briefer` (think 4096, `output_key: brief`) writes restatement, exact names, likely files, ASSUME line; the v000 solver prompt gets `{brief}`. 0 extra calls, +1 turn | L4/L5 | understanding_failure | proposed (queued 3rd) |
| CHECKCMP | Before submit, run the issue's own example from `/tmp` once and compare with the issue's expected text character by character | L1 | wrong_fix | proposed (queued 2nd) |
| SIBLING1 | Before the first edit find the closest similar code and copy its names, error types and messages | L1 | wrong_fix | proposed (queued 1st) |
| SUB-ROUTE | Router + fixed system prompt + dynamic playbook: `SequentialAgent` with stage 1 `briefer` (NO tools, `output_key: brief`, `include_contents: none` except the issue): classifies the issue (bug fix, new option or feature, error message or validation, doc-code, other) and writes a short brief plus the matching playbook lines; stage 2 `solver` keeps the fixed root prompt and gets `{brief}` in its instruction. Stage 1 calls no tools, so it costs 0 of the 28 calls (one extra model turn only). Variants: (a) playbooks inline in the briefer prompt, (b) playbooks as skill resources read by the solver (check whether `load_skill_resource` counts toward 28), (c) router picks one of 3 specialist solver sub-agents (each calling tools spends the same 28; keep them to short prompts) | L4/L5/L6 | understanding_failure, wrong_fix | proposed |
| SKILL-TEST | skill script `closest_test.py`: closest existing test file plus exact `pytest ... -k` command | L6 | wrong_tool_selection | proposed |
| SKILL-HYG | skill script `patch_check.py`: `git status --short`, flags scratch/test/config files | L6 | patch_hygiene | proposed |
| SKILL-SYN | skill script `syntax_check.py`: `py_compile` on changed files, first error | L6 | bad_edit | proposed |
| SKILL-LOC | skill script `symbols.py` (stdlib `ast`): list classes/functions or find a definition by name | L6 | too_much_iteration | proposed |
| SKILL-CONV | skill `repo-conventions`: find the closest existing example, copy its names, messages, style | L6 | wrong_fix | proposed |
| SKILL-BRIEF | skill resource `issue-brief.md`: 3-line template filled before the first edit | L6 | understanding_failure | proposed |

## Human decisions log

- 2026-11-09: pipeline approved. Scoreboard = TSV/CSV. Dev backend = Ollama Cloud 31B. `harness_rules.md` dropped (not in official docs). Lean tools only. Format of this file = Karpathy autoresearch.
- 2026-11-09: fixed budget 28 tool calls / 8 minutes; FIXED RULES block; graph tools banned; failure tags added. Risk accepted: worst case 17.0 h.
- 2026-11-09: easy-first curriculum (`dev1` -> `dev2` -> `dev`), failure registry, review every 5 experiments picks the focus tag.
- 2026-11-09: v000 = official sample minus dummy adapters, graph tools and the analyzer sub-agent, plus FIXED RULES.
- 2026-11-09 (correction): `inline_snapshot` wheel (+ asttokens, executing) REVERTED: its pytest plugin autoloads everywhere and broke 7 rich/other dev tasks (INTERNALERROR via a repo file `examples/attrs.py`). 5 dev tasks that import it stay `env_blocked` (effective dev = 19 tasks); `dirty_equals` stays. Baseline run 3 redone.
- 2026-11-09: human approved the wheel fix (inline_snapshot, dirty_equals, asttokens, executing; logged in `CHANGES_TO_DATA.txt`) and the 4-role sub-agent loop (proposer / builder / runner / main), pipelined; idea SUB-ROUTE added (fixed prompt + dynamic playbook chosen per task, must stay inside 28 calls).
- 2026-11-09 (OPEN, needs human): after the new env_blocked signatures only 13 of 24 dev tasks (7 of the 14 easy) are measurable, so stage-1 `MIN_GAIN_S1=3` (baseline already passes 4 of the 7) and `MIN_GAIN=4` are almost unreachable; real gains cannot show. Cause: the harness unpacks the newest wheel per package (starlette 1.x for fastapi snapshots that pin <0.50; broken httpbin fixture). Fix needs a `data/wheels` change (drop starlette-1.3.1/1.6.0, fix httpbin) = human OK, or lower MIN_GAIN. Loop continues meanwhile with the current values; ties/near-misses are logged, nothing is promoted.
- 2026-11-09: human asked to submit v000. Promoted to `submission/`, zipped to `build/v000/submission.zip` (sha256 7b73c588...3d3404), submitted as "autoresearch-v000 baseline". 0 submissions left today. Kaggle score goes into the `kaggle` column of `results.tsv` when it finishes; it also tells whether 28 calls / 8 min fits the 12 h runtime.
- 2026-11-09: program.md slimmed (415 -> ~230 lines); option catalogue, proposal prompt, Langfuse, output format, how-to-follow moved to `automl/REFERENCE.md`.

## Error log (agent-written; refresh after every run)

<!-- ERROR_LOG:BEGIN (agent-written; max 12 rows; one row per tag; refresh from score.py failures --version <best>) -->
focus_tag: wrong_fix   stage: 1   last_review: baseline v000 run 3 (results/automl/v000/dev_1109_1329), 5/24 passed; stable passes 7/24 over 3 runs
| tag | tasks | share | example_ids | lever_hint |
|---|---|---|---|---|
| env_blocked | 5 | 0.26 | fastapi_14186, fastapi_14266, fastapi_14459 (also 14485, 14791) | none: tests import `inline_snapshot` (plugin breaks rich if installed; see CHANGES_TO_DATA.txt) |
| wrong_fix | 5 | 0.26 | fastapi_14301, fastapi_14303, fastapi_14492 | L1 convention-copying, L2, SUB-VER |
| bad_edit | 3 | 0.16 | fastapi_14419, fastapi_14463, rich_3043 | LINT1, SKILL-SYN, TOK1 |
| understanding_failure | 3 | 0.16 | fastapi_11194, requests_6644, rich_3894 | L1 issue restatement, SUB-LOC, SKILL-BRIEF |
| wrong_tool_selection | 2 | 0.11 | fastapi_9555, rich_3278 | L1 explicit rule, TESTFIRST1 |
| too_much_iteration | 1 | 0.05 | rich_3882 | L1 edit-first rule, PEN1 |
secondary: patch_hygiene on 10 failed tasks (SKILL-HYG, TMP1)
note: 23 of 24 baseline logs show tool calls written as text (`<tool_call|>call:...`) -> TOOLFMT (v001). A `tool_format_leak` tag is queued for score.py.
<!-- ERROR_LOG:END -->
