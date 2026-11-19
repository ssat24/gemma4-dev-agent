#!/usr/bin/env python3
"""Held-out test of a prompt file on dev and/or check through the NORMAL pipeline (run_tier.sh), N times.

  ~/.venvs/gepa/bin/python automl/gepa/final_test.py --prompt-file build/gepa/<run>/best_system.md --runs 3 \
      [--tiers dev check] [--name best1] [--concurrency 1]

Builds a throwaway version `automl/versions/vlabfinal_<name>/` (gitignored) = v000 bundle with prompts/system.md
replaced by the prompt file (must already contain the FIXED RULES block; checked by check_bundle.sh), then runs
`automl/tools/run_tier.sh vlabfinal_<name> <tier>` N times per tier, serial (dev = 24 tasks, check = 30 tasks).
Prints per-run passes, stable passes (majority of runs) and writes build/gepa/final/<name>/summary.json.
Compare against v000 with `score.py compare` or by running this script on v000's own system.md as a control.
NEVER used during optimisation: dev/check ids must not be seen by GEPA (lib.make_split asserts it).
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lib  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--prompt-file", required=True, help="full system.md (with FIXED RULES block)")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--tiers", nargs="+", default=["dev", "check"], choices=["dev", "dev1", "dev2", "check"])
    ap.add_argument("--name", help="label (default: hash of the prompt)")
    ap.add_argument("--concurrency", type=int, default=1, help="1 = same as the normal loop")
    a = ap.parse_args()

    text = Path(a.prompt_file).read_text(encoding="utf-8")
    name = a.name or lib.chash(text)
    out = lib.ROOT / "build" / "gepa" / "final" / name
    out.mkdir(parents=True, exist_ok=True)
    vname = f"vlabfinal_{name}"
    vdir = lib.ROOT / "automl" / "versions" / vname
    b = lib.stage_bundle(vdir, text)  # keeps the folder: results can be re-scored with score.py show
    ok, why = lib.run_check_bundle(b)
    if not ok:
        sys.exit(f"check_bundle FAILED for {a.prompt_file}: {why}")
    print(f"bundle {b} OK; {a.runs} run(s) of {a.tiers}", flush=True)

    summary = {"prompt_file": str(a.prompt_file), "version": vname, "runs": {}}
    for tier in a.tiers:
        per_run = []
        for i in range(a.runs):
            t0 = time.time()
            rdir, rc = lib.run_tier(vname, tier, None, a.concurrency, out / f"{tier}_{i + 1}.stderr")
            res = lib.collect(rdir) if rdir else {}
            passed = sorted(t for t, r in res.items() if r["resolved"])
            per_run.append({"results_dir": str(rdir.relative_to(lib.ROOT)) if rdir else None, "rc": rc,
                            "n": len(res), "passed": passed, "wall_min": round((time.time() - t0) / 60, 1),
                            "tags": {t: r["primary"] for t, r in res.items() if not r["resolved"]}})
            print(f"[{tier} run {i + 1}/{a.runs}] rc={rc} passed {len(passed)}/{len(res)} wall {per_run[-1]['wall_min']} min "
                  f"dir={per_run[-1]['results_dir']}", flush=True)
        votes = {}
        for r in per_run:
            for t in r["tags"]:
                votes.setdefault(t, 0)
            for t in r["passed"]:
                votes[t] = votes.get(t, 0) + 1
        stable = sorted(t for t, v in votes.items() if v * 2 > len(per_run))
        summary["runs"][tier] = {"per_run": per_run, "stable_passes": stable, "n_stable": len(stable),
                                 "mean_passed": round(sum(len(r["passed"]) for r in per_run) / max(len(per_run), 1), 2)}
        print(f"[{tier}] stable passes {len(stable)}: {','.join(stable)}", flush=True)
        (out / "summary.json").write_text(json.dumps(summary, indent=1))
    print(f"summary: {out / 'summary.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
