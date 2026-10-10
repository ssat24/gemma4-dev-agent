---
name: repo-ast
description: Abstract Syntax Tree index of the Python repo in /workspace. Lists files, classes, functions with signatures and line ranges, finds where a symbol is defined, who calls it, and which tests use it. Much smaller output than reading files.
---
Run with `run_skill_script(skill_name="repo-ast", file_path="scripts/repo_ast.py", args=[<command>, <arg>])`.

| Command | args | Shows |
| --- | --- | --- |
| map | `["map"]` or `["map", "<dir>"]` | every source file + its top-level classes, functions and constants (tests hidden unless you pass a dir) |
| outline | `["outline", "<file.py>"]` | classes, methods, functions with signature, decorators and `start-end` lines, constants, imports |
| find | `["find", "<name>"]` | where a class / function / constant is defined, with signature and first docstring line |
| show | `["show", "<name>"]` or `["show", "Class.method"]` | the source of one function / class with line numbers; docstrings, long text and huge signatures collapsed. Read a function in ONE call |
| refs | `["refs", "<name>"]` | functions that call or use the name, and files that import it (tests last) |
| tests | `["tests", "<file.py or name>"]` | test files that import the module or use the name: run these after your change |

Tips:
- `map` once at the start, then `outline` the 1–3 relevant files, then `show` the function you need (instead of `read_file`).
- Before changing a function, run `refs` on it to see every caller.
- Use symbol names (`APIRouter`, `parse_header`), not sentences.
- Paths are relative to `/workspace`. The index refreshes itself after your edits.
