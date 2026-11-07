"""AutoML step for the small track: apply ONE candidate change, eval on the easy set, keep or revert.

The ideas come from the persona sub-agents (grandmaster, failure analyst, contrarian; see personas/).
This script does the mechanical part only, so the numbers decide, not the personas:

  1. copy the current best bundle -> bundles/<ID>/
  2. apply the candidate diff (candidates/<ID>.diff, paths relative to the bundle, -p1)
  3. run run_local.py on the easy task list with the local MLX backend
  4. compare pass count to the baseline on the SAME tasks
  5. keep if passes >= baseline + MIN_GAIN, else revert (bundle marked discard), log to ideas.tsv

Usage:
  .venv/bin/python research/automl_small/automl.py <ID> [--baseline results/automl_small/base_<ts>]
Noise: the easy set is 7 tasks. One task is noise, so the default keep rule needs +2 passes.
"""
import argparse
import csv
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AUTO = ROOT / "research/automl_small"
BEST = AUTO / "bundles/base"                # current best bundle (update on keep)
TASKS = ROOT / "research/tasks/small_easy.txt"
MIN_GAIN = 2


def passes(run_dir: Path):
    rows = [json.loads(l) for l in (run_dir / "results.jsonl").read_text().splitlines() if l.strip()]
    return sum(bool(r["passed"]) for r in rows), len(rows), rows


PIN = AUTO / "BASELINE_E4B_MLX.txt"   # one line: the run dir of the pinned E4B MLX baseline


def latest_baseline():
    """Pinned E4B MLX baseline (never 'latest', so 31B runs cannot become the baseline)."""
    if not PIN.exists():
        return None
    run = ROOT / PIN.read_text().strip()
    return run if (run / "results.jsonl").exists() else None


def log_idea(idea_id, change, base_pass, cand_pass, n, status):
    p = AUTO / "ideas.tsv"
    new = not p.exists()
    with p.open("a", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        if new:
            w.writerow(["id", "idea", "lever", "failure_class", "status", "baseline_delta", "evidence"])
        w.writerow([idea_id, change, "prompt", "BEHAVIOUR", status,
                    f"{cand_pass - base_pass:+d} of {n} (MLX easy set)", f"research/automl_small/candidates/{idea_id}.diff"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("idea_id")
    ap.add_argument("--baseline", type=Path, default=None)
    ap.add_argument("--change", default="")
    a = ap.parse_args()

    diff = AUTO / "candidates" / f"{a.idea_id}.diff"
    overlay = AUTO / "candidates" / a.idea_id          # multi-file candidate: a directory of full files
    if not diff.exists() and not overlay.is_dir():
        sys.exit(f"no candidate diff or overlay dir: {diff} / {overlay}")
    base_run = a.baseline or latest_baseline()
    if not base_run:
        sys.exit("no baseline run: run run_local.py on bundles/base first")
    base_pass, n, _ = passes(base_run)

    cand = AUTO / "bundles" / a.idea_id
    shutil.rmtree(cand, ignore_errors=True)
    shutil.copytree(BEST, cand)
    if overlay.is_dir():
        shutil.copytree(overlay, cand, dirs_exist_ok=True)   # full files win over the base copy (new files allowed)
        print(f"overlaid {overlay.name}/ onto {cand.relative_to(ROOT)}")
    else:
        r = subprocess.run(["patch", "-p1", "-d", str(cand), "-i", str(diff)], capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit(f"patch failed:\n{r.stdout}{r.stderr}")
        print(f"applied {diff.name} to {cand.relative_to(ROOT)}")

    subprocess.run([str(ROOT / ".venv/bin/python"), str(AUTO / "run_local.py"), str(cand),
                    "--tasks", str(TASKS), "--backend", "local-mlx"], check=False)
    cand_run = latest_candidate_run(cand.name)
    cand_pass, cn, _ = passes(cand_run)
    keep = cand_pass >= base_pass + MIN_GAIN and cn == n
    status = "keep" if keep else "discard"
    print(f"baseline {base_pass}/{n}  candidate {cand_pass}/{cn}  ->  {status.upper()}")
    if keep:
        shutil.rmtree(BEST)
        shutil.copytree(cand, BEST)           # new best bundle
    log_idea(a.idea_id, a.change or diff.stem, base_pass, cand_pass, n, status)


def latest_candidate_run(name):
    runs = sorted((ROOT / "results/automl_small").glob(f"{name}_*"))
    return runs[-1]


if __name__ == "__main__":
    main()
