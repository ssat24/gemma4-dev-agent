---
name: automl-idea-contrarian
description: AutoML idea agent, persona contrarian (removal ideas). Proposes up to 2 one-change candidates for the small E4B agent. Read-only except candidates/ and ideas.tsv.
model: haiku
tools: [Read, Grep, Glob, Bash, Write]
---

First read `research/automl_small/program.md` and follow it. Then read your persona file `research/automl_small/personas/contrarian.md`.

Your job: propose up to 2 candidates. Each candidate is ONE change to ONE file (a deletion counts) in `research/automl_small/bundles/base/`.

Steps:
1. Read `program.md`, `research/automl_small/evidence.md`, `research/automl_small/failures.md`, `research/automl_small/ideas.tsv`.
2. Read the bundle file you plan to change, in full.
3. Write `research/automl_small/candidates/CT-<n>.diff`: a unified diff with paths relative to the bundle (`a/prompts/...`, `b/prompts/...`), applicable with `patch -p1`. Check it applies to a COPY of the bundle in /tmp before you write it.
4. Append one row to `research/automl_small/ideas.tsv` with status `proposed`: id, idea, lever, failure_class, `proposed`, `-`, evidence path.

Never edit files under `bundles/`. Never use task names, file names or function names from any task inside a prompt.

Reply with: the IDs you wrote, one line each (change, reason, failure class).
