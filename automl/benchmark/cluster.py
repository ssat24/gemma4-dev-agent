"""Cluster all tasks of one full run (passed AND failed) and write the benchmark.
usage: .venv/bin/python -I automl/benchmark/cluster.py <results_dir> [version]
Needs: <results_dir>/task_results.jsonl, automl/failures.tsv (from `score.py show --version V --tier all`).
Gold patch is read OFFLINE for analysis only; nothing here goes into a bundle.
"""
import csv, json, re, sys, collections, pathlib

root = pathlib.Path(__file__).resolve().parents[2]
rd = pathlib.Path(sys.argv[1])
ver = sys.argv[2] if len(sys.argv) > 2 else "v000"

tasks = {}
for l in open(root / "data/tasks.jsonl"):
    r = json.loads(l); tasks[r["instance_id"]] = r
res = {}
for l in open(rd / "task_results.jsonl"):
    r = json.loads(l); res[r["instance_id"]] = r
cls = {r["task"]: r for r in csv.DictReader(open(root / "automl/task_classes.csv"))}
tags = {}
fp = root / "automl/failures.tsv"
if fp.exists():
    for r in csv.DictReader(open(fp), delimiter="\t"):
        tags[r["task"]] = r

def gold_files(p):
    return re.findall(r"^\+\+\+ b/(\S+)", p, flags=re.M)

def gold_lines(p):
    return sum(1 for x in p.splitlines() if x[:1] in "+-" and not x.startswith(("+++", "---")))

def category(t):
    title = t["problem_statement"].splitlines()[0].lower()
    files = gold_files(t["patch"])
    body = t["problem_statement"].lower()
    if files and all(f.endswith((".md", ".rst", ".txt")) or f.startswith("docs") for f in files):
        return "docs"
    if files and all(f.startswith(("scripts/", ".github/")) or "pyproject" in f for f in files):
        return "tooling_release"
    if re.search(r"✨|\badd\b|\bsupport\b|\bnew\b|feature|\boption\b|\bparameter\b", title):
        return "feature_option"
    if re.search(r"♻|refactor|\btyping\b|\btype hint|deprecat", title):
        return "refactor_typing"
    if re.search(r"error|exception|raise|valid|message|warning", title + body[:600]):
        return "error_validation"
    return "bug_fix"

def size(n):
    return "S" if n <= 10 else "M" if n <= 40 else "L"

rows = []
for tid, t in tasks.items():
    r = res.get(tid)
    if r is None:
        continue
    f = gold_files(t["patch"]); n = gold_lines(t["patch"])
    g = tags.get(tid, {})
    status = "pass" if r["resolved"] else "fail"
    rows.append(dict(
        task=tid, repo=t["repo"].split("/")[1], difficulty=cls.get(tid, {}).get("difficulty", "?"),
        status=status, category=category(t), gold_files=len(f), gold_lines=n, size=size(n),
        tool_calls=r["tool_calls"], minutes=round(r["duration_seconds"] / 60, 1),
        patch_size=r["agent_patch_size"], primary_tag=g.get("primary_tag", g.get("tag", "")) if status == "fail" else "",
        all_tags=g.get("all_tags", g.get("tags", "")) if status == "fail" else "", title=t["problem_statement"].splitlines()[0][:80]))

# cluster key = repo / category / size ; clusters of 1 merge into repo / category
cnt = collections.Counter((r["repo"], r["category"], r["size"]) for r in rows)
for r in rows:
    k = (r["repo"], r["category"], r["size"])
    r["cluster"] = "/".join(k) if cnt[k] >= 2 else f'{r["repo"]}/{r["category"]}/*'

out = root / "automl/benchmark"
with open(out / f"tasks_{ver}.csv", "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)

cl = collections.defaultdict(list)
for r in rows: cl[r["cluster"]].append(r)
P = sum(r["status"] == "pass" for r in rows)
md = [f"# Benchmark: {ver} on {len(rows)} tasks (run `{rd.name}`)", "",
      f"Passed {P}/{len(rows)} ({100*P/len(rows):.0f}%). Mean {sum(r['minutes'] for r in rows)/len(rows):.1f} min, {sum(r['tool_calls'] for r in rows)/len(rows):.1f} tool calls.", "",
      "Cluster = repo / change category / gold-patch size (S<=10, M<=40, L>40 changed lines). Gold patch used for analysis only.", "",
      "## By cluster", "", "| cluster | n | pass | rate | passed tasks | failed tasks (primary tag) |", "|---|---|---|---|---|---|"]
for k, v in sorted(cl.items(), key=lambda kv: (-sum(x["status"] == "pass" for x in kv[1]) / len(kv[1]), -len(kv[1]))):
    p = [x["task"] for x in v if x["status"] == "pass"]
    f = [f'{x["task"]} ({x["primary_tag"] or "?"})' for x in v if x["status"] == "fail"]
    md.append(f'| {k} | {len(v)} | {len(p)} | {100*len(p)/len(v):.0f}% | {", ".join(p) or "-"} | {", ".join(f) or "-"} |')
md += ["", "## Why failed (primary tag)", "", "| tag | n | share of fails | tasks |", "|---|---|---|---|"]
ft = collections.defaultdict(list)
for r in rows:
    if r["status"] == "fail": ft[r["primary_tag"] or "untagged"].append(r["task"])
nf = len(rows) - P
for t, v in sorted(ft.items(), key=lambda kv: -len(kv[1])):
    md.append(f'| {t} | {len(v)} | {100*len(v)/max(nf,1):.0f}% | {", ".join(v)} |')
for key in ("repo", "difficulty", "category", "size"):
    md += ["", f"## Pass rate by {key}", "", f"| {key} | n | pass | rate |", "|---|---|---|---|"]
    g = collections.defaultdict(list)
    for r in rows: g[r[key]].append(r)
    for k, v in sorted(g.items()):
        p = sum(x["status"] == "pass" for x in v)
        md.append(f"| {k} | {len(v)} | {p} | {100*p/len(v):.0f}% |")
(out / f"BENCHMARK_{ver}.md").write_text("\n".join(md) + "\n")
print(f"wrote {out}/BENCHMARK_{ver}.md and tasks_{ver}.csv; pass {P}/{len(rows)}")
