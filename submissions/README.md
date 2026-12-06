# All Kaggle submissions (bundles reconstructed from git, newest last)

Kaggle does not let you download an old `submission.zip`, so each bundle is rebuilt from the git commit that was live at upload time (`git archive <commit> submission`). `bundle/` = the files, `submission.zip` = zipped copy. Dates are Kaggle UTC.

| # | Kaggle ref | Date | Folder | Commit | Budget | Result |
|---|---|---|---|---|---|---|
| 1 | 57044794 | 10-10 | `01_57044794_v1_single-agent` | 62a8633 | 100 calls / 60 min | failed: exceeded runtime |
| 2 | 57574171 | 10-23 | `02_57574171_v3_repo-ast-skill` | fab2c4f | 100 / 60 | scored 0.05 |
| 3 | 57666328 | 10-26 | (no folder) | not committed; closest = #2 | unknown | failed: exceeded runtime |
| 4 | 57732806 | 10-28 | `04_57732806_v2_aider-sequential` | 198f6c3 | 40 calls / 10 min | failed: exceeded runtime (local 17/40 on cloud 31B) |
| 5 | 58159526 | 11-09 | `05_58159526_v000_autoresearch-baseline` | 6776b92 | 28 calls / 8 min | 0.17 public (best; final 31B bundle) |
| 6 | 59204040 | (not logged) | `submission_e4b/` (repo root) | 845914f | 28 / 8 | small-model track (E4B + LoRA smith r16) |

Rule: every new Kaggle submission gets a folder here (`NN_<ref>_<name>`), a row above, and a git tag `kaggle/<version>-<ref>`.
