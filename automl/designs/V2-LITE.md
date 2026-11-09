# V2-LITE design (from the old Kaggle submission #4, planner report 2026-11-09)

Why old v2 exceeded the runtime (likely order): ~8 turns of fixed overhead before the first edit (mapper + architect) even on easy tasks; the `verifier` agent_tool (nested turns, pytest up to 150 s, often twice); suspected nudge restart (editor ends a turn with text -> harness re-runs the whole SequentialAgent from repo_mapper; check logs for the locator running twice); map pasted twice (`include_contents` default + `{repo_map}`); 40 calls / 10 min caps. Old estimate: 20-30 counted calls, 22-35 turns in series, 6-9 min per task vs the 6 min budget (12 h / 120).

KEEP from v2: tool-less architect (0 calls); exact `EDIT n: path / OLD / NEW` plan; ISSUE NAMES copied literally; SIBLING TO COPY; CHECK snippet compared char by char with the issue's expected output; "plan the smallest likely edit, never empty"; `output_key` hand-over; first edit within 5 calls.
CUT: verifier agent_tool; mapper 6 calls -> 3 and 150-line map -> 60; "~40 calls" line; harness_rules R1-R5; `{repo_map}` placeholder; unused repo-ast skill.

## Bundle (SequentialAgent, 3 stages, at most 23 of 28 calls, ~17 turns, target 4-5 min)
- `agent.yaml`: `agent_class: SequentialAgent`, sub_agents `[locator, planner, editor]`. No skills, no verifier.
- **locator**: tools `run_command`, `read_file`; at most 3 calls, one batched grep first; think 1024; out 4096; `output_key: map`. Output <= 60 lines: ISSUE NAMES, FILES (path:lines, why), SIBLING TO COPY, CODE of edit spots (<= 25 lines each).
- **planner**: `tools: []` (0 calls); think 8192 (4096 locally same band), out 8192; no `{map}` placeholder; `output_key: plan`; reuse architect.md; add "ASSUME: <one line>" for vague issues.
- **editor**: instruction `prompts/system.md` (<= 2.5k chars): role; FIXED RULES verbatim; `{plan}`; FLOW (first call = `edit_file` from the plan; on OLD not found `read_file` once; `py_compile`; run the CHECK snippet from `/tmp` once; one named test file with `-k`; `git status --short`; `submit_patch`); caps: first edit by editor call 3, editor <= 20 calls, never end a turn with only text.
- Per-stage sampling files; temp 0.2; `include_thoughts: true`; `eval_config.yaml` as v000 (28 / 8 / 120 / 100).
- Gate: keep only if `mean_min <= v000 x 1.15` and no extra `max_time` stops; grep logs for a stage running twice per task.
