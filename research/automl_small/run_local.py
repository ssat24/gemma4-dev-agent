"""Run one small-track bundle on a task list with the LOCAL E4B model (ollama gemma4-e4b-32k).

Same contract as research/autoprompt/run_cloud.py (which uses Ollama Cloud 31B), but BACKEND=local.
Serial by default: one ollama model, one task at a time keeps the timing honest.

Usage: .venv/bin/python research/automl_small/run_local.py BUNDLE_DIR --tasks research/tasks/small_easy.txt [--par 1]
Out:   results/automl_small/<bundle>_<ts>/results.jsonl + logs/<task>.log, summary on stdout.
"""
import argparse
import importlib.util
import json
import os
import re
import sys
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from gemma_agent import monitor  # LangWatch traces/evals; no-op without LANGWATCH_API_KEY
_spec = importlib.util.spec_from_file_location("run_cloud", ROOT / "research/autoprompt/run_cloud.py")
run_cloud = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run_cloud)          # reuse bundle_env() (budgets, sampling, prompt wiring)


def run_task(task, env, logs, work):
    t0 = time.time()
    log = logs / f"{task}.log"
    e = {**os.environ, **env, "TASK": task, "FAST_WORK": str(work / task)}
    subprocess.run([str(ROOT / ".venv/bin/python"), "-u", str(ROOT / "notebooks/04-e4b-task.py")],
                   env=e, stdout=log.open("w"), stderr=subprocess.STDOUT, cwd=ROOT, timeout=20 * 60)
    text = log.read_text(errors="replace")
    stop = re.search(r"stopped: (\{.*?\})", text)
    stop = eval(stop.group(1)) if stop else {}
    tests = re.search(r"tests: (\{.*?\})", text)
    grade = work / task / "grade.txt"
    passed = grade.exists() and grade.read_text().startswith("✅")
    patch = work / task / "patch.diff"
    return dict(instance_id=task, passed=passed, calls=stop.get("steps"), minutes=stop.get("minutes"),
                submitted=stop.get("submitted"), stop=stop.get("reason"), tests=eval(tests.group(1)) if tests else None,
                patch_chars=len(patch.read_text()) if patch.exists() else 0,
                wall_min=round((time.time() - t0) / 60, 1), error=None if stop else text[-600:])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("bundle", type=Path)
    ap.add_argument("--tasks", type=Path, required=True)
    ap.add_argument("--par", type=int, default=1)
    ap.add_argument("--backend", default="local-mlx", help="local-mlx (default, MLX) | local (GGUF) | local-e2b")
    a = ap.parse_args()
    bundle = a.bundle.resolve()
    env = run_cloud.bundle_env(bundle)
    env["BACKEND"] = a.backend
    if not Path(env["AGENT_PROMPT"]).exists():       # submission layout: prompt lives in prompts/, not sub_agents/
        env["AGENT_PROMPT"] = str(bundle / "prompts" / "harness_rules.md")
    tasks = [t.strip() for t in a.tasks.read_text().splitlines() if t.strip()]
    out = ROOT / "results" / "automl_small" / f"{bundle.name}_{datetime.now():%Y%m%d_%H%M%S}"
    logs, work = out / "logs", Path("/tmp/automl_small") / bundle.name
    logs.mkdir(parents=True)
    print(f"bundle={bundle.name} backend={a.backend} tasks={len(tasks)} par={a.par} out={out}", flush=True)
    rows = []
    monitor.init()
    with ThreadPoolExecutor(a.par) as pool:
        for r in pool.map(lambda t: run_task(t, env, logs, work), tasks):
            rows.append(r)
            with (out / "results.jsonl").open("a") as f:
                f.write(json.dumps(r) + "\n")
            monitor.record_task(bundle.name, r["instance_id"], stop={"reason": r["stop"], "steps": r["calls"]},
                                passed=r["passed"], patch_chars=r["patch_chars"], tests=r["tests"], backend=a.backend)
            print(f"{'PASS' if r['passed'] else 'fail'}  {r['instance_id']:22} calls={r['calls']} "
                  f"min={r['minutes']} stop={r['stop']} patch={r['patch_chars']}", flush=True)
    n = sum(r["passed"] for r in rows)
    print(f"TOTAL {n}/{len(rows)} pass  empty_patch={sum(not r['patch_chars'] for r in rows)}  "
          f"mean_min={sum((r['minutes'] or 0) for r in rows) / max(len(rows), 1):.1f}")


if __name__ == "__main__":
    main()
