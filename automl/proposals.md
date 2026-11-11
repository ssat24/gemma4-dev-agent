# Proposals log (agent-owned; main session appends one row per proposal)

| date | proposer idea | lever | target tag | version | outcome |
|---|---|---|---|---|---|
| 2026-11-09 | NEW-TOOLFMT: rule 'native calls only, one per turn, no repeats' (23 of 24 baseline logs show tool calls written as text; ends the turn, burns a nudge) | L1 | understanding_failure | v001 | DISCARD: dev1 3/14 vs baseline 4/14 (net -1, need +3); leaks unchanged (parser artifact, not wording) |
| 2026-11-09 | NEW-EDITCHECK (variant of LINT1): re-read on old_string-not-found, py_compile after .py edit, real newlines (evidence: rich_3043, rich_3278 not-found; fastapi_14463 literal 
) | L1 | bad_edit | v002 | DISCARD: dev1 4/14 = baseline (net 0), mean 2.4 min vs 1.9, prompt +338 chars: tie rule not met |
| 2026-11-09 | planner report on old submission #4 -> ideas SIBLING1, CHECKCMP, PLAN0, V2LITE queued (design: automl/designs/V2-LITE.md) | L1/L4/L5 | wrong_fix, understanding_failure | - | queued |
| 2026-11-09 | SIBLING1: copy names/messages from closest similar code (from old submission #4) | L1 | wrong_fix | v003 | DISCARD: dev1 4/14 = baseline (net 0), mean 2.4 min vs 1.9: tie rule not met |
| 2026-11-10 | NEW-NOWRITE: drop write_file/get_status tools (from v000 log analysis: 95% of write_file = scratch scripts) | L4 | too_much_iteration | v004 | DISCARD: dev1 1/14 vs 4/14 (net -3); v000 control at same concurrency 4 = 4/14; more empty patches/time stops, 2x tokens. Removing the tool hurt, did not help |
| 2026-11-11 | CHECKCMP (run issue example from /tmp, compare) | L1 | wrong_fix | v005 | DISCARD: bench 1/17 vs v000 3/17 and 0/17 (control noise 0-3); 4 max_time stops, 3.4 min vs 1.6 |
| 2026-11-11 | UNDERSTAND1 (restate issue in 3 lines) | L1 | understanding_failure | v006 | DISCARD: bench 3/17 = control run 1, slower, no signal |
| 2026-11-11 | EDIT10+LOC3 (<=3 searches, first edit by call 10) | L1 | too_much_iteration | v007 | DISCARD: bench 2/17, dev1 4/14 = v000 (net 0), 0 empty patches but 2.3 min vs 1.9, longer prompt: tie rule not met |
| 2026-11-11 | THINK1 (thinking_budget 2048) | L2 | too_much_iteration | v008 | DISCARD: bench 4/17 but dev1 3/14 vs 4/14 (net -1, need +3) |
| 2026-11-11 | TEMP0 (temperature 0.0) | L2 | wrong_fix | v009 | DISCARD: bench 2/17, slower, more tokens |
| 2026-11-11 | PLAN0 (tool-less briefer then solver) | L4 | understanding_failure | v010 | DISCARD: bench 1/17, 7 empty patches |
| 2026-11-11 | NOTE: 17-task benchmark is too noisy (v000 control 3/17 then 0/17); only use it to drop clear losers (slower AND fewer passes); real tests = dev1 | - | - | - | - |
