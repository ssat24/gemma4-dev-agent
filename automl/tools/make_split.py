#!/usr/bin/env python3
"""Deterministic split of the 129 benchmark tasks into smoke/dev/check/reserve.

Usage: make_split.py [--csv PATH] [--out PATH] [--seed 20261109] [--force]
Stdlib only. Same CSV + seed -> byte-identical JSON.
"""
import argparse
import csv
import hashlib
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GROUPS = ["TEACHER_SOLVED", "E4B_SOLVED", "HARD_31B_FAILS", "UNTESTED"]
REPOS = ["fastapi", "rich", "requests", "httpx"]
EXPECT_GROUP = {"TEACHER_SOLVED": 32, "E4B_SOLVED": 8, "HARD_31B_FAILS": 34, "UNTESTED": 55}
EXPECT_GR = {
    "E4B_SOLVED": {"fastapi": 2, "rich": 3, "requests": 3},
    "TEACHER_SOLVED": {"fastapi": 19, "rich": 10, "requests": 3},
    "HARD_31B_FAILS": {"fastapi": 19, "rich": 10, "requests": 5},
    "UNTESTED": {"fastapi": 27, "rich": 25, "requests": 2, "httpx": 1},
}
SMOKE = ["requests_7315", "fastapi_14459", "rich_3506"]
FORCED_CHECK = ["httpx_3672"]
# (dev quota, check quota) per group
QUOTA = {"TEACHER_SOLVED": (16, 16), "E4B_SOLVED": (4, 4), "HARD_31B_FAILS": (4, 6), "UNTESTED": (0, 4)}


def load_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    ids = [r["task"] for r in rows]
    if len(ids) != 129 or len(set(ids)) != 129:
        raise ValueError(f"CSV must have exactly 129 unique task ids, got {len(ids)} rows / {len(set(ids))} unique")
    for g, n in EXPECT_GROUP.items():
        got = sum(1 for r in rows if r["group"] == g)
        if got != n:
            raise ValueError(f"group {g}: expected {n} tasks, got {got}")
    for g, repos in EXPECT_GR.items():
        for repo in REPOS:
            got = sum(1 for r in rows if r["group"] == g and r["repo"] == repo)
            if got != repos.get(repo, 0):
                raise ValueError(f"group {g} repo {repo}: expected {repos.get(repo, 0)}, got {got}")
    by_id = {r["task"]: r for r in rows}
    for t in SMOKE:
        if by_id.get(t, {}).get("group") != "E4B_SOLVED":
            raise ValueError(f"smoke task {t} missing or not E4B_SOLVED")
    for t in FORCED_CHECK:
        if by_id.get(t, {}).get("group") != "UNTESTED":
            raise ValueError(f"forced check task {t} missing or not UNTESTED")
    return rows


def allocate(avail, quota):
    """Largest-remainder split of quota across repos, proportional to avail, capped at avail."""
    total = sum(avail.values())
    if quota > total:
        raise ValueError(f"quota {quota} > available {total}")
    alloc = {r: 0 for r in avail}
    if quota == 0:
        return alloc
    alloc = {r: quota * n // total for r, n in avail.items()}
    rem = {r: quota * n % total for r, n in avail.items()}
    order = sorted(avail, key=lambda r: (-rem[r], -avail[r], r))
    left = quota - sum(alloc.values())
    while left > 0:
        progressed = False
        for r in order:
            if left > 0 and alloc[r] < avail[r]:
                alloc[r] += 1
                left -= 1
                progressed = True
        if not progressed:
            raise ValueError("cannot allocate quota")
    return alloc


def take(pools, alloc):
    """Pop alloc[repo] tasks from the front of each repo pool."""
    out = []
    for repo in sorted(alloc):
        out += pools[repo][: alloc[repo]]
        pools[repo] = pools[repo][alloc[repo]:]
    return out


def build_split(rows, seed):
    rng = random.Random(seed)
    dev, check = [], []
    for g in GROUPS:
        dq, cq = QUOTA[g]
        # one seeded shuffle per (group, repo), in fixed order, lists pre-sorted by task id
        pools = {}
        for repo in REPOS:
            ids = sorted(r["task"] for r in rows if r["group"] == g and r["repo"] == repo)
            if ids:
                rng.shuffle(ids)
                pools[repo] = ids
        if g == "E4B_SOLVED":
            rest = sorted(t for p in pools.values() for t in p if t not in SMOKE)
            extra = rng.choice(rest)
            g_dev = SMOKE + [extra]
            g_check = [t for t in rest if t != extra]
        else:
            forced = FORCED_CHECK if g == "UNTESTED" else []
            for repo in pools:
                pools[repo] = [t for t in pools[repo] if t not in forced]
            g_dev = take(pools, allocate({r: len(p) for r, p in pools.items()}, dq))
            g_check = list(forced) + take(
                pools, allocate({r: len(p) for r, p in pools.items()}, cq - len(forced)))
        if (len(g_dev), len(g_check)) != (dq, cq):
            raise ValueError(f"group {g}: got dev/check {len(g_dev)}/{len(g_check)}, want {dq}/{cq}")
        dev += g_dev
        check += g_check
    used = set(dev) | set(check)
    reserve = [r["task"] for r in rows if r["task"] not in used]
    return {"smoke": sorted(SMOKE), "dev": sorted(dev), "check": sorted(check), "reserve": sorted(reserve)}


def render_table(tiers, group, repo):
    cols = GROUPS + REPOS + ["TOTAL"]
    lines = ["%-8s" % "tier" + "".join("%16s" % c for c in cols)]
    for name in ("smoke", "dev", "check", "reserve"):
        ts = tiers[name]
        vals = [sum(1 for t in ts if group[t] == g) for g in GROUPS]
        vals += [sum(1 for t in ts if repo[t] == r) for r in REPOS] + [len(ts)]
        lines.append("%-8s" % name + "".join("%16d" % v for v in vals))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--csv", default=str(ROOT / "automl" / "task_classes.csv"))
    ap.add_argument("--out", default=str(ROOT / "automl" / "split.json"))
    ap.add_argument("--seed", type=int, default=20261109)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    out = Path(a.out)
    if out.exists() and not a.force:
        print(f"error: {out} exists; use --force to overwrite", file=sys.stderr)
        return 1
    try:
        rows = load_csv(a.csv)
        tiers = build_split(rows, a.seed)
    except (ValueError, KeyError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    group = {r["task"]: r["group"] for r in rows}
    repo = {r["task"]: r["repo"] for r in rows}
    assert set(tiers["smoke"]) <= set(tiers["dev"])
    assert not set(tiers["dev"]) & set(tiers["check"])
    assert sorted(tiers["dev"] + tiers["check"] + tiers["reserve"]) == sorted(group)
    data = {
        "seed": a.seed,
        "csv_sha256": hashlib.sha256(Path(a.csv).read_bytes()).hexdigest(),
        "tiers": tiers,
        "task_group": group,
        "task_repo": repo,
    }
    out.write_text(json.dumps(data, sort_keys=True, indent=1) + "\n", encoding="utf-8")
    print(render_table(tiers, group, repo))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
