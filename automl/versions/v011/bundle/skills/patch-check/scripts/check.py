import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
ROOT = "/workspace"
CONFIGS = {"conftest.py", "pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini", "setup.py"}
SCRATCH_RE = re.compile(r"^(repro|reproduce|debug|scratch|tmp|temp|check|try)", re.I)


def is_test(path):
    base = os.path.basename(path)
    parts = path.split("/")[:-1]
    return (base.startswith("test_") and base.endswith(".py")) or base.endswith("_test.py") or "tests" in parts or "test" in parts


def main():
    files, fix, has_src = [], [], False
    try:
        r = subprocess.run(["git", "-C", ROOT, "status", "--porcelain", "--untracked-files=all"],
                           capture_output=True, text=True, timeout=20)
        out = r.stdout
    except Exception as e:
        out = ""
        fix.append("FIX git status failed: %s" % type(e).__name__)
    for line in out.splitlines():
        if len(line) < 4:
            continue
        xy, path = line[:2], line[3:]
        if " -> " in path:
            path = path.split(" -> ")[-1]
        path = path.strip().strip('"')
        deleted = "D" in xy
        tag = "?" if xy == "??" else ("A" if "A" in xy else "M")
        base = os.path.basename(path)
        t, c = is_test(path), base in CONFIGS
        s = tag == "?" and (SCRATCH_RE.match(base) is not None or ("/" not in path and base.endswith(".py")))
        if not t and not c and not s:
            has_src = True
        if deleted:
            continue
        files.append("%s %s" % (tag, path))
        if t:
            fix.append("FIX test file changed: %s" % path)
        if c:
            fix.append("FIX config file changed: %s" % path)
        if s:
            fix.append("FIX scratch file: %s" % path)
        full = os.path.join(ROOT, path)
        if path.endswith(".py") and os.path.isfile(full):
            try:
                with open(full, "rb") as f:
                    compile(f.read(), path, "exec")
            except SyntaxError as e:
                fix.append("FIX syntax %s:%s: %s" % (path, e.lineno, e.msg))
                if e.text:
                    fix.append("  " + e.text.strip()[:120])
            except Exception as e:
                fix.append("FIX syntax %s:0: %s" % (path, type(e).__name__))
    if not has_src:
        fix.append("FIX no source change (empty patch scores zero)")
    last = "RESULT: OK" if not fix else "RESULT: FIX (%d)" % sum(1 for x in fix if x.startswith("FIX"))
    fix = [x[:200] for x in fix]
    files = [x[:200] for x in files]
    room = max(0, 39 - len(fix))
    shown = files[:room]
    if len(files) > room:
        shown = files[:max(0, room - 1)] + ["... %d more files" % (len(files) - max(0, room - 1))]
    lines = (shown + fix)[:39]
    while len("\n".join(lines + [last])) > 3000 and lines:
        lines.pop(0)
    print("\n".join(lines + [last]))


try:
    main()
except Exception as e:
    print("RESULT: OK (check skipped: %s)" % type(e).__name__)
