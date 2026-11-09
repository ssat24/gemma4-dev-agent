# Proposals log (agent-owned; main session appends one row per proposal)

| date | proposer idea | lever | target tag | version | outcome |
|---|---|---|---|---|---|
| 2026-11-09 | NEW-TOOLFMT: rule 'native calls only, one per turn, no repeats' (23 of 24 baseline logs show tool calls written as text; ends the turn, burns a nudge) | L1 | understanding_failure | v001 | DISCARD: dev1 3/14 vs baseline 4/14 (net -1, need +3); leaks unchanged (parser artifact, not wording) |
| 2026-11-09 | NEW-EDITCHECK (variant of LINT1): re-read on old_string-not-found, py_compile after .py edit, real newlines (evidence: rich_3043, rich_3278 not-found; fastapi_14463 literal 
) | L1 | bad_edit | v002 | DISCARD: dev1 4/14 = baseline (net 0), mean 2.4 min vs 1.9, prompt +338 chars: tie rule not met |
| 2026-11-09 | planner report on old submission #4 -> ideas SIBLING1, CHECKCMP, PLAN0, V2LITE queued (design: automl/designs/V2-LITE.md) | L1/L4/L5 | wrong_fix, understanding_failure | - | queued |
| 2026-11-09 | SIBLING1: copy names/messages from closest similar code (from old submission #4) | L1 | wrong_fix | v003 | DISCARD: dev1 4/14 = baseline (net 0), mean 2.4 min vs 1.9: tie rule not met |
