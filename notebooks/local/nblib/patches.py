"""Unified-diff parsing and per-task features (gold files, symbols, size, issue signals)."""

import re
from pathlib import Path

import numpy as np
import pandas as pd

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")
SYMBOL_RE = re.compile(r"(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)")
GENERIC_STEMS = {"__init__", "utils", "util", "main", "base", "core", "types", "models", "helpers", "common", "compat"}
SIZE_BINS = [-1, 5, 20, 80, 300, np.inf]
SIZE_LABELS = ["XS (≤5)", "S (≤20)", "M (≤80)", "L (≤300)", "XL (>300)"]


def _clean_path(p):
    p = p.split("\t")[0].strip()
    return p[2:] if p.startswith(("a/", "b/")) else p


def parse_patch(text):
    """Return {'files': [...], 'malformed': int, 'unterminated': bool}. Each file: path, added, deleted, hunks, symbols, status."""
    files, cur, old_path = [], None, None
    rem_old = rem_new = 0
    malformed = 0

    def new_file(path):
        f = {"path": path, "added": 0, "deleted": 0, "hunks": 0, "symbols": set(), "status": "modified", "_hdr": False}
        files.append(f)
        return f

    for line in (text or "").splitlines():
        if rem_old > 0 or rem_new > 0:                      # inside a hunk
            tag = line[:1]
            if tag in "+-" and tag:
                if tag == "+":
                    cur["added"] += 1
                    rem_new -= 1
                else:
                    cur["deleted"] += 1
                    rem_old -= 1
                m = SYMBOL_RE.match(line[1:].strip())
                if m:
                    cur["symbols"].add(m.group(1))
                continue
            if tag == " " or line == "":
                rem_old -= 1
                rem_new -= 1
                continue
            if tag == "\\":
                continue
            malformed += 1
            rem_old = rem_new = 0                            # fall through: treat as header
        if line.startswith("\\"):
            continue
        if line.startswith("diff --git "):
            m = re.match(r"diff --git a/(\S+) b/(\S+)", line)
            cur = new_file(m.group(2) if m else line[11:].strip())
            continue
        if line.startswith("--- "):
            old_path = _clean_path(line[4:])
            continue
        if line.startswith("+++ "):
            new_path = _clean_path(line[4:])
            if cur is None or cur["_hdr"]:
                cur = new_file(new_path)
            cur["_hdr"] = True
            if new_path == "/dev/null":
                cur["path"], cur["status"] = old_path, "deleted"
            else:
                cur["path"] = new_path
                if old_path == "/dev/null":
                    cur["status"] = "added"
            continue
        m = HUNK_RE.match(line)
        if m and cur is not None:
            rem_old = int(m.group(2)) if m.group(2) is not None else 1
            rem_new = int(m.group(4)) if m.group(4) is not None else 1
            cur["hunks"] += 1
            sm = SYMBOL_RE.search(m.group(5) or "")
            if sm:
                cur["symbols"].add(sm.group(1))
    for f in files:
        f.pop("_hdr", None)
        f["symbols"] = sorted(f["symbols"])
    return {"files": files, "malformed": malformed, "unterminated": rem_old > 0 or rem_new > 0}


def is_test_path(p):
    """True for tests/, test_*.py, *_test.py, conftest.py."""
    p = p.lower()
    return bool(re.search(r"(^|/)(tests?|testing)/", p) or re.search(r"(^|/)test_[^/]*\.py$", p)
                or p.endswith("_test.py") or p.endswith("conftest.py"))


def task_features(row):
    """Gold files/symbols and size stats from the reference patch + test patch."""
    p = parse_patch(row["patch"])
    src = [f for f in p["files"] if not is_test_path(f["path"])]
    tp = parse_patch(row["test_patch"])
    new_tests = re.findall(r"^\+\s*(?:async\s+)?def\s+(test_\w+)", row["test_patch"], flags=re.M)
    added = sum(f["added"] for f in p["files"])
    deleted = sum(f["deleted"] for f in p["files"])
    return pd.Series({
        "gold_files": [f["path"] for f in src],
        "gold_symbols": sorted({s for f in src for s in f["symbols"]}),
        "n_files": len(p["files"]), "n_src_files": len(src),
        "n_hunks": sum(f["hunks"] for f in p["files"]),
        "added": added, "deleted": deleted, "churn": added + deleted,
        "adds_new_file": any(f["status"] == "added" for f in p["files"]),
        "n_test_files": len(tp["files"]), "n_new_tests": len(new_tests),
        "patch_ok": (not p["malformed"]) and (not p["unterminated"]) and bool(p["files"]),
    })


def mentions(text, needles):
    """True if any needle (≥3 chars) appears as a whole word in text."""
    t = text.lower()
    return any(re.search(r"(?<![\w/])" + re.escape(n.lower()) + r"(?![\w])", t) for n in needles if len(n) >= 3)


def signal_row(r):
    """What the issue text reveals about where the fix is."""
    text = r["problem_statement"] + "\n" + r["hints_text"]
    stems = [Path(p).stem for p in r["gold_files"] if Path(p).stem not in GENERIC_STEMS and len(Path(p).stem) >= 4]
    return pd.Series({
        "mentions_file_path": mentions(text, r["gold_files"]),
        "mentions_module": mentions(text, stems),
        "mentions_symbol": mentions(text, r["gold_symbols"]),
        "has_traceback": "Traceback (most recent call last)" in text,
        "has_code_block": "```" in text or "\n    " in r["problem_statement"],
    })


def enrich(df):
    """Add patch features, size bucket and issue signals to the tasks dataframe."""
    df = df.copy()
    df["hints_text"] = df["hints_text"].fillna("")
    feat = df.apply(task_features, axis=1)
    df = pd.concat([df.drop(columns=[c for c in feat.columns if c in df.columns]), feat], axis=1)
    df["problem_words"] = df["problem_statement"].str.split().str.len().fillna(0).astype(int)
    df["has_hints"] = df["hints_text"].str.strip().ne("")
    df["size_bucket"] = pd.cut(df["churn"], bins=SIZE_BINS, labels=SIZE_LABELS)
    sig = df.apply(signal_row, axis=1)
    df = pd.concat([df.drop(columns=[c for c in sig.columns if c in df.columns]), sig], axis=1)
    df["any_location_hint"] = df[["mentions_file_path", "mentions_module", "mentions_symbol", "has_traceback"]].any(axis=1)
    return df


def _self_test():
    t1 = parse_patch("--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,3 @@ def foo():\n a\n+b\n c\n--- a/y.py\n+++ b/y.py\n@@ -5 +5 @@\n-q\n+r\n")
    t2 = parse_patch("diff --git a/n.py b/n.py\nnew file mode 100644\n--- /dev/null\n+++ b/n.py\n@@ -0,0 +1,2 @@\n+class Bar:\n+    pass\n")
    assert [f["path"] for f in t1["files"]] == ["x.py", "y.py"] and t1["files"][0]["symbols"] == ["foo"]
    assert t1["files"][1]["added"] == 1 and not t1["unterminated"] and t1["malformed"] == 0
    assert t2["files"][0]["status"] == "added" and t2["files"][0]["symbols"] == ["Bar"]


_self_test()
