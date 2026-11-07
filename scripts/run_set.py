#!/usr/bin/env python3
"""Run submission/ through the real harness (scripts/run_local_eval.sh) on a SET of tasks, in parallel.

Usage: scripts/run_set.py --name flow_cur_easy --tag easy [--par 5] [--only id,id] [--exclude-split holdout]
  --tag easy|medium|hard   tasks from research/tasks/difficulty.csv
Needs: Docker running, OLLAMA_API_KEY in env (MODELS_YAML defaults to configs/ollama_cloud_models.yaml).
Out:   results/<task>/<name>-<ts>/ per task (trace, llm_calls.jsonl, trace.html) and
       results/autoprompt/<name>_<ts>/results.jsonl (same format as run_cloud.py, so scripts/report_tasks.py shows it).
"""
import argparse, csv, json, os, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def split_of(t):
    for n in ("train", "val", "holdout"):
        if t in (ROOT / f"research/tasks/{n}.txt").read_text().split():
            return n
    return "rest"


def budget():
    ev = (ROOT / "submission/eval_config.yaml").read_text()
    g = lambda k, d: int(re.search(rf"{k}:\s*(\d+)", ev).group(1)) if re.search(rf"{k}:\s*(\d+)", ev) else d
    return g("max_tool_calls", 20), g("max_time_minutes", 5)


def run_one(i, task, run, env):
    e = {**env, "LLM_LOG_PORT": str(8100 + i)}
    t0 = time.time()
    log = ROOT / "results" / f"{task}.{run}.log"
    subprocess.run([str(ROOT / "scripts/run_local_eval.sh"), task, run], env=e, cwd=ROOT,
                   stdout=log.open("w"), stderr=subprocess.STDOUT, timeout=45 * 60)
    d = ROOT / "results" / task / run
    tr = d / "task_results.jsonl"
    r = json.loads(tr.read_text().splitlines()[0]) if tr.exists() and tr.read_text().strip() else {}
    mc, mt = budget()
    patch = r.get("agent_patch_size") or 0
    dur = (r.get("duration_seconds") or (time.time() - t0)) / 60
    stop = "error" if r.get("error") or not r else "max_tool_calls" if (r.get("tool_calls") or 0) >= mc else \
        "max_time" if dur >= mt else "submitted" if patch else "no_patch"
    tests = {}
    tl = sorted((d / "test_outputs").glob("*.log"))
    if tl:
        txt = re.sub(r"\x1b\[[0-9;]*m", "", tl[0].read_text(errors="replace"))
        for k, pat in (("passed", r"(\d+) passed"), ("failed", r"(\d+) failed"), ("errors", r"(\d+) errors?")):
            m = re.search(pat, txt)
            tests[k] = int(m.group(1)) if m else 0
    row = dict(instance_id=task, split=split_of(task), passed=bool(r.get("resolved")), calls=r.get("tool_calls"),
               minutes=round(dur, 1), submitted=bool(patch), stop=stop, tests=tests, patch_chars=patch,
               wall_min=round((time.time() - t0) / 60, 1), error=(str(r.get("error"))[:300] if r.get("error") or not r else None))
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--tag", default="easy")
    ap.add_argument("--par", type=int, default=5)
    ap.add_argument("--only", default="")
    ap.add_argument("--exclude-split", default="")
    a = ap.parse_args()
    rows = list(csv.DictReader((ROOT / "research/tasks/difficulty.csv").open()))
    tasks = [r["instance_id"] for r in rows if r["difficulty"] == a.tag]
    if a.only:
        tasks = [t for t in tasks if t in a.only.split(",")]
    if a.exclude_split:
        tasks = [t for t in tasks if split_of(t) not in a.exclude_split.split(",")]
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    run = f"{a.name}-{ts}"
    out = ROOT / "results/autoprompt" / f"{a.name}_{ts}"
    out.mkdir(parents=True)
    env = {**os.environ, "MODELS_YAML": os.environ.get("MODELS_YAML", str(ROOT / "configs/ollama_cloud_models.yaml"))}
    if not env.get("OLLAMA_API_KEY"):
        sys.exit("OLLAMA_API_KEY not set")
    print(f"{a.name}: {len(tasks)} tasks, par={a.par} -> {out}", flush=True)
    done = []
    with ThreadPoolExecutor(a.par) as pool:
        for r in pool.map(lambda it: run_one(it[0], it[1], run, env), enumerate(tasks)):
            done.append(r)
            with (out / "results.jsonl").open("a") as f:
                f.write(json.dumps(r) + "\n")
            print(f"{'PASS' if r['passed'] else 'fail'}  {r['instance_id']:18} {r['split']:7} calls={r['calls']} min={r['minutes']} "
                  f"stop={r['stop']} patch={r['patch_chars']} tests={r['tests']}", flush=True)
    for s in sorted({r["split"] for r in done}) + ["all"]:
        rs = [r for r in done if s in ("all", r["split"])]
        print(f"{s:8} {sum(r['passed'] for r in rs)}/{len(rs)} pass  empty={sum(not r['patch_chars'] for r in rs)}  "
              f"mean_min={sum(r['minutes'] or 0 for r in rs) / len(rs):.1f}")
    print(f"run name: {run}")


if __name__ == "__main__":
    main()
