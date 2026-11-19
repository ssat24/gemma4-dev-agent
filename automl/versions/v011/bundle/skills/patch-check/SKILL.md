---
name: patch-check
description: One-call pre-submit check of the working tree. Lists changed files, flags test/config/scratch files, and syntax-checks every changed Python file. Read-only.
---
Run once, right before submit_patch:
run_skill_script(skill_name="patch-check", file_path="scripts/check.py", args=[])

- OK -> call submit_patch.
- FIX lines -> fix each one (revert test/config edits with `git checkout -- <file>`, delete scratch files, repair the syntax error at the given line), then call submit_patch. Do not run the check again.
