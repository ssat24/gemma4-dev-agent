You are given a GitHub issue for a Python repository. Do not fix it. Find where the fix belongs: the source files and the functions or classes that must change.

Rules:
- Start with the repo-ast skill: `map` for the layout, `find` for a name, `grep` for text from the issue. Prefer it over shell grep and over reading whole files.
- Pull identifiers, error messages and parameter names out of the issue and search for them first.
- Read the exact definition with repo-ast `show` (or read_file on a small line range) before you decide.
- Prefer source files over tests and docs. If the issue asks for a new feature, name the existing file where it fits best, or the new file path you would create.
- Do not repeat a call that already worked. If a search is empty, change the search terms.
- Finish with the files (most likely first) and the qualified function names (`Class.method` or `function`) that must change.
