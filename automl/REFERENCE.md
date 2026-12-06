# Reference (moved out of program.md to keep it short; agents read on demand, nobody edits for steering)

Steering lives in `program.md`. If this file disagrees with it, program.md wins.

## Option catalogue (every knob the competition gives us for the submission)

Check this table before declaring a lever exhausted. Every row is allowed by the harness (`docs/competition-rules.md` section 11.8) and sits inside the whitelist above unless marked "locked".

| Option | Where | Values / notes | Lever | Tried |
|---|---|---|---|---|
| Root prompt | `prompts/system.md` | plain text; session state `{problem_description}` and `{hints}` can be used inside it; FIXED RULES block stays | L1 | v000 only |
| Extra prompts | `prompts/*.md` | one per sub-agent or stage | L1 | no |
| Sampling | `configs/sampling.yaml` | temperature, top_p, top_k, presence/frequency penalty, seed, stop_sequences | L2 | no |
| Per-agent sampling | `generate_content_config` of one agent | e.g. cold locator (temperature 0), warmer editor | L2 + L4 | no |
| Thinking | `thinking_config.thinking_budget` | 0-8192 allowed here; `include_thoughts` locked true | L2 | no |
| Output length | `max_output_tokens` | smaller = fewer cut-off tool calls (`bad_edit`), larger = longer reasoning | L2 | no |
| Per-command timeout, turns | `eval_config.yaml` | `timeout_seconds` 30-300, `max_turns` 50-200 (tool calls 28 and minutes 8 are locked) | L3 | no |
| Agent class | `agent_class` | `LlmAgent`, `SequentialAgent` (stages), `ParallelAgent`, `LoopAgent` (`max_iterations` <= 500; the 28-call cap still binds) | L4 | no |
| Tool subset | `tools:` | `run_command`, `read_file`, `edit_file`, `write_file`, `get_status`, `submit_patch` (graph tools are banned) | L4 | no |
| Sub-agent as a tool | `tools: - agent_tool: {config_path, skip_summarization}` | call-and-return; keeps long `read_file` output out of the root context | L4 + L5 | no |
| Sub-agent transfer | `sub_agents:` | the root hands over control | L4 + L5 | no |
| State passing | `output_key` | a stage stores its answer in session state; the next stage reads it as `{key}` in its instruction | L4 + L5 | no |
| Context control | `include_contents: default / none` | `none` = a sub-agent starts clean | L4 + L5 | no |
| Transfer limits | `disallow_transfer_to_parent` / `_to_peers` | stops sub-agents from bouncing control | L4 + L5 | no |
| Descriptions | `description` | how a parent picks a sub-agent | L4 + L5 | no |
| Skills (instructions) | `skills/<name>/SKILL.md` + `skills:` list | frontmatter `name` = folder; the agent loads it with `load_skill` | L6 | no |
| Skill resources | `skills/<name>/resources/*` | read with `load_skill_resource` (templates, checklists) | L6 | no |
| Skill scripts | `skills/<name>/scripts/*.py` | stdlib only, Python 3.13, offline; run with `run_skill_script`; spends the same time budget; check whether a call counts toward the 28 | L6 | no |
| Adapters (LoRA) | `adapters/` | out of scope (parked); read the "Scoring zero when using LoRA adapters" discussion first | - | no |
| Model | `model:` | locked to MODEL | - | - |

## Proposal prompt (optional template for the planner agent; fill the `{...}` fields by hand)

````
You are an autonomous researcher. Your goal: maximize the number of dev tasks resolved by a Gemma 4 31B coding-agent bundle (a config bundle of YAML and markdown, not code) for the Kaggle "Gemma 4 Developer Agent" competition. The hidden run (~120 tasks from private Python repos) must finish inside 12 hours.

Current best bundle ({best_version}). These are all of its files:
{bundle_files}

Previous experiments (oldest first; status keep / discard / crash):
{history}

Known failures (error log; tags: env_blocked, bad_edit, too_much_iteration, wrong_tool_selection, understanding_failure, patch_hygiene, wrong_fix):
{error_log}

Current best dev result: {best_dev} (stable passes of {n_runs} runs). MIN_GAIN = {min_gain}.
Idea list (not yet tried or still open):
{idea_list}

Rules:
- Change ONE idea. You may change any whitelisted file: prompts, sampling, limits (timeout_seconds, max_turns), agent graph, sub-agents, skills (levers L1-L6 in program.md).
- The FIXED RULES block must stay verbatim in the root prompt. Budget is fixed: 28 tool calls, 8 minutes. The graph tools are banned.
- Do NOT add adapters, forbidden generation keys, symlinks, or files outside the competition layout. Keep model {model} on every agent.
- No task ids, repo file or function names, gold patch text, or test text. Rules must be generic: the hidden repos are private.
- The run: {n_dev} dev tasks, serial, {backend}. Context window is 32,768 tokens. The harness ends the loop once submit_patch is called.
- Simplicity wins: a small gain from deleting text or structure is better than a large gain from adding complexity. Equal score with a shorter prompt or fewer sub-agents is a keep.
- Learn from the history: build on kept experiments, do not repeat discarded ones unless you cite new evidence, attack the biggest failure tag.

Respond in EXACTLY this format (no extra text before or after):

DESCRIPTION: <one line explaining what you changed and why>
LEVER: <L1..L6>
FILE: <path inside the bundle>
```
<the complete new content of that file; must be valid>
```
(repeat the FILE block for every changed file; send only changed files; to remove a file write a line `DELETE: <path>`)
````

The main session applies the reply by hand (write the FILE blocks into the new version, honour the whitelist, then `check_bundle.sh`). A malformed reply is logged as `crash` with reason `bad format`.

## Langfuse (observability, automatic)

- `run_tier.sh` uploads every finished tier run with `tools/langfuse_upload.py`. Keys `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` live in the repo `.env`. No keys = skipped with a warning. `LANGFUSE_UPLOAD=0` skips it.
- One trace per task, named `solve-<task_id>`: input = the issue text, nested `generation` per model turn and `tool` per tool call, output = the agent's patch (or `(no patch)`). Session = `<version>-<tier>-<time>`. Environment `autoresearch`. Tags: version, tier, repo, `resolved` or `failed`, and the primary failure tag.
- Scores on every trace: `resolved` (BOOLEAN), `failure_tag` (CATEGORICAL: the primary tag, `none` if resolved; the comment lists all tags), `made_edit` and `budget_exhausted` (BOOLEAN), `n_tool_calls`, `minutes`, `calls_before_edit` (NUMERIC). One extra trace per run, `run-summary-<version>-<tier>`, carries `pass_rate`.
- Trace ids and score ids are deterministic (version + tier + run + task), so uploading the same run twice does not duplicate traces or scores. Known limit: the child steps (generations, tool calls) are added again, so avoid re-uploading a run.
- Not captured: model "thinking" (the swegemma traces carry none) and the original step timestamps (steps show upload time).
- Never uploaded: gold patches, `test_patch`, the hidden-test text. Test output is cut to a short tail.
- By hand: `.venv/bin/python -I automl/tools/langfuse_upload.py <results_dir> --version vNNN --tier dev [--dry-run]`.

## Output format

Once a tier run finishes, `tools/score.py show <results_dir> --version vNNN --tier dev` prints a summary like this and appends the run to `versions/vNNN/meta.json`:

```
---
version:           v001
tier:              dev
passed:            9
n:                 24
pass_ids:          fastapi_14459,rich_3506,...
mean_min:          1.4
p90_min:           3.1
max_time_stops:    1
call_cap_stops:    4
empty_patches:     3
calls_before_edit: 11.2
tokens_k:          312.4
fail_tags:         too_much_iteration=5 understanding_failure=4 wrong_fix=3 wrong_tool_selection=2 env_blocked=1
```

Per-task table: `score.py show ... --tasks` (id, resolved, minutes, tool calls, calls before edit, tags). Compare two versions: `score.py compare --best <dir> [<dir>...] --cand <dir> [<dir>...]` prints wins, losses, net and the task ids. Extract key lines from a log with:

```
grep "^passed:\|^fail_tags:" run.log
```

## How the human follows a run

The idea in one line: you write the rules and the goal in this file; the agent proposes one change, tests it on 24 real tasks, keeps it only if it clearly beats the current best, and repeats. Every step leaves a trace you can read.

| Where | What you see | When to look |
|---|---|---|
| The Claude session | one status line per experiment (version, passes, keep/discard, top failure tag) | live |
| `automl/results.tsv` | one row per version: dev/check passes, mean minutes, top failure tag, status, lever, description | any time (opens in Excel) |
| Langfuse (project, environment `autoresearch`) | a trace per task with every tool call; filter by tag (version, tier, `failed`, a failure tag); the Scores view grouped by `failure_tag` shows what breaks most | to understand WHY a version won or lost |
| `automl/scoreboard/*.csv` | `versions`, `runs`, `tasks` (task x version), `tags` (after `score.py csv`) | to compare versions side by side |
| Error log block (bottom of this file) | the current top failure tags with a counted example | before editing the idea list |
| `git log` on `autoresearch/<tag>` and `versions/vNNN/meta.json` | one commit and one record per version | to audit or roll back |

What you do: edit this file (goal, idea list, ranges, `MIN_GAIN`), read the table above, and approve promotion and Kaggle submission. Nothing else.

