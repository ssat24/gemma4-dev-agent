"""Build repository-navigation examples (issue -> gold files + gold symbols) from data/tasks.jsonl.

gold_files/new_files come from the `patch` only (never test_patch). gold_symbols = innermost def/class
holding each changed old-side line, read from the base-commit snapshot (data/snapshots/<id>.tgz).
Output: research/nav/data/<split>.jsonl (derived from data/, gitignored via `data/`).

Usage:
  .venv/bin/python research/nav/dataset.py
"""
import ast
import csv
import json
import re
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TASKS = ROOT / "data" / "tasks.jsonl"
SNAPS = ROOT / "data" / "snapshots"
SPLIT_DIR = ROOT / "research" / "tasks"
OUT = ROOT / "research" / "nav" / "data"
SPLITS = ["train", "val", "holdout", "rest"]
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_patch(patch):
    """Return {path: {"new": bool, "lines": [old-side line numbers]}} in patch order."""
    files, cur, old, in_hunk = {}, None, 0, False
    block = None  # open change block: [insertion_anchor, has_minus]

    def close():
        nonlocal block
        if block and not block[1]:
            files[cur]["lines"].append(block[0])
        block = None

    for line in patch.splitlines() + ["@@ end"]:
        m = HUNK.match(line)
        if line.startswith("+++ ") or m or line == "@@ end":
            close()
        if line.startswith("+++ "):
            path = line[4:].split("\t")[0]
            cur = path[2:] if path.startswith("b/") else path
            files[cur] = {"new": False, "lines": []}
            in_hunk = False
        elif m and cur:
            old, in_hunk = int(m[1]), True
            files[cur]["new"] = files[cur]["new"] or (m[1] == "0" and m[2] == "0")
        elif in_hunk and line[:1] in "-+ ":
            tag = line[:1]
            if tag == " ":
                close()
                old += 1
                continue
            block = block or [max(old - 1, 1), False]
            if tag == "-":
                block[1] = True
                files[cur]["lines"].append(old)
                old += 1
    return files


def scopes(tree):
    """Yield (start, end, qualified name) for every def/class."""
    out = []

    def walk(node, prefix):
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + ch.name
                start = min([ch.lineno] + [d.lineno for d in ch.decorator_list])
                out.append((start, ch.end_lineno, name))
                walk(ch, name + ".")
            else:
                walk(ch, prefix)

    walk(tree, "")
    return out


def symbols_for(lines, tree):
    sc = scopes(tree)
    names = []
    for n in lines:
        hits = [s for s in sc if s[0] <= n <= s[1]]
        name = min(hits, key=lambda s: s[1] - s[0])[2] if hits else "<module>"
        if name not in names:
            names.append(name)
    return names


def read_snapshot_file(iid, path):
    with tarfile.open(SNAPS / f"{iid}.tgz") as tf:
        return tf.extractfile("./" + path).read().decode("utf-8", errors="replace")


def gold_symbols(iid, files):
    out = {}
    for path, info in files.items():
        if info["new"] or not path.endswith(".py"):
            continue
        try:
            tree = ast.parse(read_snapshot_file(iid, path))
            out[path] = symbols_for(info["lines"], tree)
        except (SyntaxError, KeyError, OSError, tarfile.TarError) as e:
            print(f"WARNING {iid} {path}: {type(e).__name__}: {e}")
            out[path] = []
    return out


def load_splits():
    split_of = {}
    for s in SPLITS[:3]:
        for iid in (SPLIT_DIR / f"{s}.txt").read_text().split():
            split_of[iid] = s
    return split_of


def load_difficulty():
    with (SPLIT_DIR / "difficulty.csv").open() as f:
        rows = list(csv.reader(f))[1:]
    return {r[0]: r[2] for r in rows if len(r) > 2}


def build_row(task, split, diff):
    files = parse_patch(task["patch"])
    iid = task["instance_id"]
    return {
        "instance_id": iid,
        "repo": task["repo"],
        "split": split,
        "difficulty": diff.get(iid, "unknown"),
        "gold_files": list(files),
        "new_files": [p for p, i in files.items() if i["new"]],
        "gold_symbols": gold_symbols(iid, files),
        "problem_statement": task["problem_statement"],
        "hints_text": task["hints_text"],
    }


def main():
    split_of, diff = load_splits(), load_difficulty()
    rows = {s: [] for s in SPLITS}
    for line in TASKS.open():
        t = json.loads(line)
        s = split_of.get(t["instance_id"], "rest")
        rows[s].append(build_row(t, s, diff))
    OUT.mkdir(parents=True, exist_ok=True)
    print(f"{'split':8} {'n':>4} {'avg_files':>10} {'with_new':>9}")
    for s, rs in rows.items():
        (OUT / f"{s}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rs))
        avg = sum(len(r["gold_files"]) for r in rs) / max(len(rs), 1)
        print(f"{s:8} {len(rs):>4} {avg:>10.2f} {sum(bool(r['new_files']) for r in rs):>9}")
    for r in (rows["train"] or rows["rest"])[:2]:
        print(json.dumps({k: v for k, v in r.items() if k != "problem_statement"}, indent=1)[:1500])


if __name__ == "__main__":
    main()
