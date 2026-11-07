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
| grep | `["grep", "<regex or text>"]` or `["grep", "<regex>", "<dir>"]` | every match in code and text files, each line tagged with its function. Source first, then tests, then docs; translated docs hidden. Use it instead of shell `grep` |
| show | `["show", "<name>"]` or `["show", "Class.method"]` | the source of one function / class with line numbers; docstrings, long text and huge signatures collapsed. Read a function in ONE call |
| show | `["show", "<file>:<line>"]` | the function around that line (.py), or 40 lines around it (any text file). Use it after `grep` instead of `read_file` |
| refs | `["refs", "<name>"]` | functions that call or use the name, and files that import it (tests last) |
| tests | `["tests", "<file.py or name>"]` | test files that import the module or use the name: run these after your change |

Tips:
- `map` once at the start, then `grep` / `find` / `outline`, then `show` the function or `file:line` you need (instead of `read_file`).
- Before changing a function, run `refs` on it to see every caller.
- Use symbol names (`APIRouter`, `parse_header`), not sentences.
- Paths are relative to `/workspace`. The index refreshes itself after your edits.
