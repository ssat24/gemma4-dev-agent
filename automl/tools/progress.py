#!/usr/bin/env python3
"""Write the ASCII progress chart into automl/GUIDE.md (between PROGRESS markers) from automl/results.tsv.

usage: progress.py [--results automl/results.tsv] [--guide automl/GUIDE.md]
Run after every results.tsv row. Only stdlib. Safe to run twice.
"""
import argparse
import csv
import os
import sys

BEGIN = "<!-- PROGRESS:BEGIN (auto-written by tools/progress.py; do not edit) -->"
END = "<!-- PROGRESS:END -->"
WIDTH = 24


def parse_ratio(s):
    try:
        a, b = s.split("/")
        a, b = int(a), int(b)
        return (a, b) if b > 0 else None
    except (ValueError, AttributeError):
        return None


def build(rows):
    if not rows:
        return "(no experiments logged yet)"
    out = ["%-8s %-30s  %-6s %4s  %-7s  %-5s  %-8s  %s" % (
        "version", "dev pass", "check", "min", "status", "lever", "vs best", "idea")]
    out.append("-" * 100)
    best = None  # (passed, n) of the last keep
    for r in rows:
        v = r.get("version", "?")
        d = parse_ratio(r.get("dev_pass", ""))
        status = r.get("status", "?")
        if d:
            bar = "#" * round(WIDTH * d[0] / d[1])
            bar = bar.ljust(WIDTH, ".")
            dev = "%s %2d/%-2d" % (bar, d[0], d[1])
        else:
            dev = "(crash)".ljust(WIDTH + 6)
        if best is None or not d:
            delta = "   -  "
        else:
            diff = d[0] - round(best[0] * d[1] / best[1])  # best scaled to this row's task count (stages differ)
            mark = "UP  " if diff > 0 else ("DOWN" if diff < 0 else "SAME")
            delta = "%s %+d" % (mark, diff)
        if status == "keep" and d:
            best = d
        elif best is None and d:
            best = d
        out.append("%-8s %s  %-6s %4s  %-7s  %-5s  %-8s  %s" % (
            v, dev, r.get("check_pass", "-"), r.get("mean_min", "-"), status,
            r.get("lever", "-"), delta, r.get("description", "")[:60]))
    keeps = [r for r in rows if r.get("status") == "keep"]
    out.append("")
    out.append("best so far: %s (%s on dev)   experiments: %d   keep: %d   discard: %d   crash: %d" % (
        keeps[-1]["version"] if keeps else "-", keeps[-1].get("dev_pass", "-") if keeps else "-", len(rows),
        len(keeps), sum(1 for r in rows if r.get("status") == "discard"),
        sum(1 for r in rows if r.get("status") == "crash")))
    out.append("path of the best: " + " -> ".join("%s(%s)" % (r["version"], r.get("dev_pass", "-")) for r in keeps) if keeps else "path of the best: -")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="automl/results.tsv")
    ap.add_argument("--guide", default="automl/GUIDE.md")
    a = ap.parse_args(argv)
    rows = []
    if os.path.exists(a.results):
        with open(a.results, newline="") as f:
            rows = [r for r in csv.DictReader(f, delimiter="\t") if r.get("version")]
    block = BEGIN + "\n```\n" + build(rows) + "\n```\n" + END
    txt = open(a.guide).read()
    if BEGIN in txt and END in txt:
        pre, rest = txt.split(BEGIN, 1)
        post = rest.split(END, 1)[1]
        txt = pre + block + post
    else:
        sys.exit("PROGRESS markers missing in " + a.guide)
    open(a.guide, "w").write(txt)
    print(build(rows))


if __name__ == "__main__":
    main()
