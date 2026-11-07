"""Repo AST index: map / outline / find / refs / tests for the Python repo in /workspace.

Usage: repo_ast.py <command> [arg]
  map [dir]          source files + their top-level classes/functions (tests, docs, examples hidden unless dir given)
  outline <file>     classes, methods, functions (signature, decorators, line range), constants, imports
  find <name>        where a symbol is defined (exact, then suffix, then substring match)
  show <name>        source of one function/class with line numbers; docstrings and long text collapsed
  show <file>:<line> the function around that line (.py) or a 40-line window (any text file)
  refs <name>        functions that call / use the name, and files that import it
  tests <file|name>  test files that import the module or use the name
  grep <regex> [dir] matches in code + text files, each tagged with its function; source first, then tests,
                     then docs; translated docs hidden

Parsed files are cached in /tmp (keyed by mtime + size), so later calls only re-parse edited files.
Output is capped below the harness 5000-char limit.
"""

import ast
import json
import os
import re
import sys

ROOT = os.environ.get("REPO_AST_ROOT") or ("/workspace" if os.path.isdir("/workspace") else os.getcwd())
CACHE = os.environ.get("REPO_AST_CACHE", "/tmp/repo_ast_cache.json")
LIMIT = 4800
SKIP_DIRS = {".git", "__pycache__", ".venv", "venv", "env", "node_modules", "build", "dist", ".tox", ".nox",
             ".mypy_cache", ".pytest_cache", ".ruff_cache", "site-packages", ".eggs"}


DOC_DIRS = {"docs", "docs_src", "doc", "examples", "example", "benchmarks", "benchmark", "tutorial", "demo"}
TEXT_EXT = {".py", ".md", ".rst", ".txt", ".toml", ".cfg", ".ini", ".yaml", ".yml", ".json", ".html", ".sh", ".pyi"}
CHANGELOG = re.compile(r"(change|release|history|news)", re.I)
LANG_DIR = re.compile(r"^[a-z]{2}(-[a-z]{2,4})?$", re.I)   # docs/ja/, docs/pt-BR/, docs/zh-hant/ ...


def is_translation(rel):
    """docs/<lang>/... for any language except English (needs a sibling 'en' dir)."""
    parts = rel.split("/")
    for i, p in enumerate(parts[:-1]):
        if LANG_DIR.match(p) and p.lower() != "en" and os.path.isdir(os.path.join(ROOT, *parts[:i], "en")):
            return True
    return False


def is_doc(rel):
    return any(p in DOC_DIRS for p in rel.split("/")[:-1])


def is_test(rel):
    parts = rel.split("/")
    name = parts[-1]
    return name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py" or \
        any(p in ("tests", "test", "testing") for p in parts[:-1])


def module_name(rel):
    mod = rel[:-3].replace("/", ".")
    for prefix in ("src.", "lib."):
        if mod.startswith(prefix):
            mod = mod[len(prefix):]
    return mod[:-9] if mod.endswith(".__init__") else mod


def short(node, n=80):
    try:
        s = ast.unparse(node)
    except Exception:
        return "?"
    return s if len(s) <= n else s[:n - 3] + "..."


def signature(fn):
    ret = f" -> {short(fn.returns, 40)}" if fn.returns is not None else ""
    return f"({short(fn.args, 100)}){ret}"


def doc1(node):
    d = ast.get_docstring(node, clean=True)
    return d.strip().splitlines()[0][:100] if d else ""


def used_names(node):
    """Names a function calls or reads (Name ids and attribute names)."""
    out = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Name):
            out.add(n.id)
        elif isinstance(n, ast.Attribute):
            out.add(n.attr)
    return out


def index_file(path, rel):
    src = open(path, encoding="utf-8", errors="replace").read()
    tree = ast.parse(src)
    defs, consts, imports = [], [], []

    def add_def(n, qual, kind):
        defs.append({"k": kind, "q": qual, "l": n.lineno, "e": getattr(n, "end_lineno", n.lineno),
                     "s": signature(n) if kind != "class" else
                     (f"({', '.join(short(b, 40) for b in n.bases)})" if n.bases else ""),
                     "d": [short(d, 40) for d in n.decorator_list], "doc": doc1(n),
                     "u": sorted(used_names(n)) if kind != "class" else []})

    for n in tree.body:
        if isinstance(n, ast.ClassDef):
            add_def(n, n.name, "class")
            for m in n.body:
                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    add_def(m, f"{n.name}.{m.name}", "method")
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            add_def(n, n.name, "def")
        elif isinstance(n, (ast.Assign, ast.AnnAssign)):
            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
            for t in targets:
                if isinstance(t, ast.Name) and (t.id.isupper() or t.id.startswith("__") or t.id in ("app", "cli")):
                    consts.append({"n": t.id, "l": n.lineno, "v": short(n.value, 60) if n.value else ""})
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            imports += [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            base = "." * n.level + (n.module or "")
            imports += [f"{base}:{a.name}" for a in n.names]
    return {"lines": len(src.splitlines()), "defs": defs, "consts": consts, "imports": sorted(set(imports))}


def load_index():
    try:
        cache = json.load(open(CACHE))
        if cache.get("root") != ROOT:
            cache = {}
    except Exception:
        cache = {}
    files, old, errors = {}, cache.get("files", {}), []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.endswith(".egg-info"))
        for f in sorted(filenames):
            if not f.endswith(".py"):
                continue
            path = os.path.join(dirpath, f)
            rel = os.path.relpath(path, ROOT)
            st = os.stat(path)
            key = [st.st_mtime, st.st_size]
            if rel in old and old[rel]["key"] == key:
                files[rel] = old[rel]
                continue
            try:
                files[rel] = {"key": key, **index_file(path, rel)}
            except (SyntaxError, ValueError, RecursionError):
                errors.append(rel)
    try:
        json.dump({"root": ROOT, "files": files}, open(CACHE, "w"))
    except OSError:
        pass
    return files, errors


class Out:
    def __init__(self):
        self.lines, self.size, self.dropped = [], 0, 0

    def add(self, line):
        if self.size + len(line) + 1 > LIMIT:
            self.dropped += 1
            return
        self.lines.append(line)
        self.size += len(line) + 1

    def show(self, hint="narrow the query"):
        print("\n".join(self.lines) if self.lines else "(no results)")
        if self.dropped:
            print(f"... {self.dropped} more lines cut ({hint})")


def resolve_file(files, arg):
    arg = arg.removeprefix("/workspace/").removeprefix("./")
    if arg in files:
        return arg
    hits = [r for r in files if r.endswith("/" + arg) or r == arg or module_name(r) == arg]
    return hits[0] if len(hits) == 1 else (hits or None)


def match_defs(files, name):
    """(rel, def) pairs: exact qualname/name, then dotted suffix, then case-insensitive substring."""
    name = name.split(":")[-1]
    tail = name.split(".")[-1]
    exact, suffix, sub = [], [], []
    for rel, info in files.items():
        mod = module_name(rel)
        for d in info["defs"]:
            full = f"{mod}.{d['q']}"
            if d["q"] == name or full == name or (d["q"].split(".")[-1] == name and "." not in name):
                exact.append((rel, d))
            elif full.endswith("." + name) or d["q"].endswith("." + tail) and name.endswith(d["q"]):
                suffix.append((rel, d))
            elif tail.lower() in d["q"].lower():
                sub.append((rel, d))
        for c in info["consts"]:
            if c["n"] == tail:
                exact.append((rel, {"k": "const", "q": c["n"], "l": c["l"], "e": c["l"], "s": " = " + c["v"],
                                    "d": [], "doc": ""}))
    return exact or suffix or sub


def cmd_map(files, arg):
    scope = (arg or "").removeprefix("/workspace/").strip("./")
    rows, hidden = [], {"test": 0, "docs/examples": 0}
    for rel, info in files.items():
        if scope and not (rel == scope or rel.startswith(scope + "/")):
            continue
        if not scope and is_test(rel):
            hidden["test"] += 1
            continue
        if not scope and is_doc(rel):
            hidden["docs/examples"] += 1
            continue
        top = [d for d in info["defs"] if d["k"] != "method"]
        names = [("class " if d["k"] == "class" else "") + d["q"] for d in top]
        consts = [c["n"] for c in info["consts"]]
        body = ", ".join(names[:12]) + (f", +{len(names) - 12}" if len(names) > 12 else "")
        if consts:
            body += (" | " if body else "") + ", ".join(consts[:6]) + (" ..." if len(consts) > 6 else "")
        rows.append((rel, info["lines"], len(top), f"{rel} ({info['lines']}): {body}" if body else f"{rel} ({info['lines']})"))
    out = Out()
    if sum(len(r[3]) + 1 for r in rows) > LIMIT - 200:      # too big: one line per directory
        dirs = {}
        for rel, lines, ndefs, _ in rows:
            d = dirs.setdefault(os.path.dirname(rel) or ".", [0, 0, []])
            d[0] += lines; d[1] += ndefs; d[2].append(os.path.basename(rel))
        out.add("(per directory; use: map <dir> for details)")
        for d, (lines, ndefs, names) in sorted(dirs.items()):
            out.add(f"{d}/ ({len(names)} files, {lines} lines, {ndefs} defs): " + ", ".join(names[:10])
                    + (f", +{len(names) - 10}" if len(names) > 10 else ""))
    else:
        for row in rows:
            out.add(row[3])
    if not scope:
        out.add("[hidden: " + ", ".join(f"{n} {k} files" for k, n in hidden.items() if n) + "; use: map <dir>]")
    out.show("use: map <dir>")


def cmd_outline(files, arg):
    rel = resolve_file(files, arg)
    if not isinstance(rel, str):
        print(f"file not found or ambiguous: {arg}" + (f" -> {rel[:10]}" if rel else ""))
        return
    info, out = files[rel], Out()
    out.add(f"{rel} ({info['lines']} lines)  module: {module_name(rel)}")
    if info["imports"]:
        out.add("imports: " + ", ".join(info["imports"][:25]) + (" ..." if len(info["imports"]) > 25 else ""))
    for c in info["consts"]:
        out.add(f"{c['l']:>6}  {c['n']} = {c['v']}")
    for d in info["defs"]:
        ind = "    " if d["k"] == "method" else ""
        kw = "class" if d["k"] == "class" else "def"
        name = d["q"].split(".")[-1] if d["k"] == "method" else d["q"]
        dec = " ".join("@" + x for x in d["d"])
        out.add(f"{d['l']:>6}-{d['e']:<6}{ind}{dec + ' ' if dec else ''}{kw} {name}{d['s']}")
    out.show("use read_file with start_line/end_line")


def cmd_find(files, arg):
    out = Out()
    for rel, d in match_defs(files, arg)[:40]:
        dec = " ".join("@" + x for x in d["d"])
        out.add(f"{rel}:{d['l']}-{d['e']}  {d['k']} {d['q']}{d['s']}" + (f"  {dec}" if dec else ""))
        if d.get("doc"):
            out.add(f"        \"{d['doc']}\"")
    out.show()


def enclosing(info, line):
    """Innermost def/method/class of an indexed file that contains the line."""
    best = None
    for d in info["defs"]:
        if d["l"] <= line <= d["e"] and (best is None or d["l"] >= best["l"]):
            best = d
    return best


def show_window(rel, line, half=20):
    lines = open(os.path.join(ROOT, rel), encoding="utf-8", errors="replace").read().splitlines()
    s, e = max(1, line - half), min(len(lines), line + half)
    out = Out()
    out.add(f"{rel}:{s}-{e} (of {len(lines)})")
    for i in range(s, e + 1):
        out.add(f"{i:>6}  {lines[i - 1][:160]}")
    out.show(f"use read_file {rel} with start_line/end_line")


def cmd_show(files, arg):
    m = re.match(r"^(.+?):(\d+)$", arg.strip())
    if m and os.path.isfile(os.path.join(ROOT, m.group(1).removeprefix("/workspace/").removeprefix("./"))):
        rel, line = m.group(1).removeprefix("/workspace/").removeprefix("./"), int(m.group(2))
        d = enclosing(files[rel], line) if rel in files else None
        if d is None or d["e"] - d["l"] > 120:              # module level, non-.py, or a huge class: a window
            return show_window(rel, line)
        arg = f"{module_name(rel)}.{d['q']}"
    hits = match_defs(files, arg)
    hits = [h for h in hits if h[1]["k"] != "const"]
    if not hits:
        print(f"not found: {arg} (try: find {arg})")
        return
    if len(hits) > 1 and len({(r, d["q"]) for r, d in hits}) > 1:
        exact = [h for h in hits if h[1]["q"] == arg or h[1]["q"].endswith("." + arg)]
        if len(exact) != 1:
            print("several matches, pass Class.method or use find:")
            for r, d in hits[:10]:
                print(f"  {r}:{d['l']}  {d['k']} {d['q']}")
            return
        hits = exact
    rel, d = hits[0]
    lines = open(os.path.join(ROOT, rel), encoding="utf-8", errors="replace").read().splitlines()
    node = next((n for n in ast.walk(ast.parse("\n".join(lines)))
                 if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.lineno == d["l"]), None)
    hide = {}                                   # first hidden line -> (last hidden line, label)
    for n in ast.walk(node) if node else []:
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.end_lineno - n.lineno >= 2:
            hide[n.lineno + 1] = (n.end_lineno - 1, f"{n.end_lineno - n.lineno - 1} lines of text")
    out, i = Out(), d["l"]
    out.add(f"{rel}:{d['l']}-{d['e']}  {d['k']} {d['q']}")
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
        body = node.body[0].lineno
        if body - node.lineno > 15:             # huge signature (e.g. Annotated[..., Doc(...)] params): names only
            a = node.args
            names = [x.arg for x in a.posonlyargs + a.args] + ([f"*{a.vararg.arg}"] if a.vararg else []) + \
                [x.arg for x in a.kwonlyargs] + ([f"**{a.kwarg.arg}"] if a.kwarg else [])
            out.add(f"{node.lineno:>6}  def {node.name}({', '.join(names)})"[:1500])
            out.add(f"{'':>6}  ... signature lines {node.lineno}-{body - 1} hidden ({len(names)} params; outline / read_file for types)")
            i = body
    while i <= d["e"]:
        if i in hide:
            last, label = hide[i]
            out.add(f"{'':>6}  ... {label} (lines {i}-{last})")
            i = last + 1
            continue
        out.add(f"{i:>6}  {lines[i - 1][:160]}")
        i += 1
    out.show(f"use read_file {rel} with start_line/end_line for the rest")


def cmd_refs(files, arg):
    tail = arg.split(".")[-1].split(":")[-1]
    out, users, importers = Out(), [], []
    for rel, info in files.items():
        for d in info["defs"]:
            if tail in d.get("u", []) and d["q"].split(".")[-1] != tail:
                users.append(f"{rel}:{d['l']}  {d['q']}" + ("  [test]" if is_test(rel) else ""))
        if any(i.split(":")[-1].split(".")[-1] == tail or i.endswith("." + tail) for i in info["imports"]):
            importers.append(rel + ("  [test]" if is_test(rel) else ""))
    users.sort(key=lambda s: "[test]" in s)
    importers.sort(key=lambda s: "[test]" in s)
    out.add(f"used in {len(users)} functions:")
    for u in users:
        out.add("  " + u)
    out.add(f"imported in {len(importers)} files:")
    for i in importers:
        out.add("  " + i)
    out.show()


def cmd_tests(files, arg):
    rel = resolve_file(files, arg)
    mods = {module_name(rel)} if isinstance(rel, str) else set()
    tail = arg.split("/")[-1].removesuffix(".py").split(".")[-1]
    out, hits = Out(), []
    for t, info in files.items():
        if not is_test(t):
            continue
        imp = [i for i in info["imports"] if i.split(":")[0].lstrip(".") in mods
               or any(i.split(":")[0].lstrip(".").startswith(m + ".") for m in mods)
               or i.split(":")[-1] == tail]
        used = [d["q"] for d in info["defs"] if tail in d.get("u", [])]
        if imp or used:
            hits.append((-len(used), t, imp, used))
    for _, t, imp, used in sorted(hits):
        out.add(f"{t}: {len(used)} tests use it" + (f"  imports {', '.join(imp[:3])}" if imp else ""))
    out.show()


def scan(rx, scope):
    """Files with matching lines, split into 0 source, 1 tests, 2 docs/examples/other text."""
    groups, hidden = {0: [], 1: [], 2: []}, 0
    for dirpath, dirnames, filenames in os.walk(os.path.join(ROOT, scope)):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.endswith(".egg-info"))
        for f in sorted(filenames):
            if os.path.splitext(f)[1] not in TEXT_EXT:
                continue
            path = os.path.join(dirpath, f)
            rel = os.path.relpath(path, ROOT)
            try:
                if os.path.getsize(path) > 2_000_000:
                    continue
                lines = open(path, encoding="utf-8", errors="replace").read().splitlines()
            except OSError:
                continue
            hits = [(i, s) for i, s in enumerate(lines, 1) if rx.search(s)]
            if not hits:
                continue
            if is_translation(rel):
                hidden += 1
                continue
            groups[1 if is_test(rel) else 2 if is_doc(rel) or not f.endswith(".py") else 0].append((rel, hits))
    return groups, hidden


def cmd_grep(files, arg):
    parts = arg.rsplit(" ", 1)
    scope = ""
    if len(parts) == 2 and os.path.isdir(os.path.join(ROOT, parts[1].removeprefix("/workspace/").strip("/"))):
        arg, scope = parts[0], parts[1].removeprefix("/workspace/").strip("./")
    try:
        rx = re.compile(arg)
    except re.error:
        rx = re.compile(re.escape(arg))
    groups, hidden = scan(rx, scope)
    if not any(groups.values()) and rx.pattern != re.escape(arg):   # "str(exc)" meant literally
        rx = re.compile(re.escape(arg))
        groups, hidden = scan(rx, scope)
    out, total = Out(), sum(len(h) for g in groups.values() for _, h in g)
    nfiles = sum(len(g) for g in groups.values())
    out.add(f"{total} matches in {nfiles} files" + (f" ({hidden} translated doc files hidden)" if hidden else ""))
    # docs: code examples first, prose next, changelogs last
    groups[2].sort(key=lambda x: (CHANGELOG.search(x[0]) is not None, not x[0].endswith(".py"), x[0]))
    for g, label, per_file in ((0, "source", 6), (1, "tests", 4), (2, "docs / examples / other text", 2)):
        if not groups[g]:
            continue
        out.add(f"== {label}")
        for rel, hits in groups[g]:
            info = files.get(rel)
            out.add(f"{rel}  ({len(hits)})")
            for i, s in hits[:per_file]:
                d = enclosing(info, i) if info else None
                out.add(f"{i:>6}  {s.strip()[:120]}" + (f"   [{d['q']}]" if d else ""))
            if len(hits) > per_file:
                out.add(f"        ... +{len(hits) - per_file} more in this file")
    out.show("narrow the regex or pass a dir: grep <regex> <dir>")


def main(argv):
    argv = [a for a in argv if a != "--"]
    if len(argv) == 1 and " " in argv[0].strip():          # model sent "find X" as one string
        argv = argv[0].split(None, 1)
    cmds = {"map": cmd_map, "outline": cmd_outline, "find": cmd_find, "show": cmd_show, "refs": cmd_refs,
            "tests": cmd_tests, "grep": cmd_grep}
    if not argv or argv[0] not in cmds or (argv[0] not in ("map",) and len(argv) < 2):
        print(__doc__)
        return
    files, errors = load_index()
    cmds[argv[0]](files, " ".join(argv[1:]))
    if errors:
        print(f"[{len(errors)} files could not be parsed: {', '.join(errors[:3])}]")


if __name__ == "__main__":
    main(sys.argv[1:])
