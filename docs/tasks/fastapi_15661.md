# fastapi_15661 — "👷 Automate release preparation"

## Problem
- Problem statement is an empty PR template. Only clue: "based on fastapi/asyncer#608".
- No hints.

## What the hidden test needs (`tests/test_prepare_release.py`)
- Module: `scripts/prepare_release.py` (imported as `from scripts.prepare_release import ...`).
- Names: `RELEASE_NOTES_HEADER`, `BumpType`, `app` (Typer), `bump_version`, `get_release_notes_body`,
  `update_release_notes`, `update_version_file`.
- Errors: `RuntimeError` with text "must be greater", "already contain", "Could not find", "is empty".
- CLI: `prepare <major|minor|patch> --version-file --release-notes-file --date` prints
  `Prepared release X (YYYY-MM-DD)`; options also read env vars `PREPARE_RELEASE_*`.

## How rules can solve it (R3 + R4)
Clues the agent CAN find in the repo:
| Clue in repo | Leads to |
| --- | --- |
| `scripts/add_latest_release_date.py` | new file goes in `scripts/`, release header regex `## X.Y.Z (date)` |
| `docs/en/docs/release-notes.md` starts with front-matter + `# Release Notes\n\n## Latest Changes` | `RELEASE_NOTES_HEADER` = text before `## Latest Changes` |
| `fastapi/__init__.py` has `__version__ = "..."` | `update_version_file` regex |
| `scripts/tests/` imports `from scripts.x import` | module path `scripts/prepare_release.py` |
| other `scripts/*.py` use `typer` | CLI = `typer.Typer()` named `app` |
| name "prepare release" + bump types | `prepare` command, `BumpType` enum major/minor/patch |

Names the agent can NOT know for sure: exact error strings, env var names. Use plain, obvious wording.

## Expected result
- Hard task. Partial chance only. Good test of R3 ("guess the most obvious name, copy repo conventions").

## Run only this task
```bash
swegemma eval --tasks data/tasks.jsonl --snapshots-dir data/snapshots \
  --submission-dir submission --results-dir results/local_tasks/fastapi_15661 \
  --sandbox docker --task-id fastapi_15661
```
