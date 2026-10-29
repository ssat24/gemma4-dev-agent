"""Run a bundle on many tasks in parallel with Ollama Cloud (31B), one process per task (notebooks/04-e4b-task.py).

The model runs in the cloud; each task gets its own /tmp workspace (git, grep, pytest only).
Usage: .venv/bin/python research/autoprompt/run_cloud.py BUNDLE_DIR [--splits train,val] [--par 6] [--only id,id]
Out: results/autoprompt/<bundle>_<ts>/results.jsonl + logs/<task>.log, table on stdout.
"""
import argparse
import json
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def bundle_env(bundle):
    ev = yaml.safe_load((bundle / "eval_config.yaml").read_text())["evaluation"]
    sm = yaml.safe_load(next(bundle.glob("*/sampling.yaml")).read_text())
    env = dict(MAX_TOOL_CALLS=ev["max_tool_calls"], MAX_TIME_MIN=ev["max_time_minutes"], MAX_TURNS=ev["max_turns"],
               CMD_TIMEOUT=ev["timeout_seconds"], MAX_TOKENS=sm["max_output_tokens"],
               TEMPERATURE=sm["temperature"], TOP_P=sm["top_p"], AGENT_PROMPT=bundle / "prompts" / ("system.md" if (bundle / "prompts/system.md").exists() else "harness_rules.md"))
    if "run_skill_script" not in (bundle / "agent.yaml").read_text() and "skills:" not in (bundle / "agent.yaml").read_text():
        env["NO_SKILL_TOOL"] = "1"
    if "SequentialAgent" in (bundle / "agent.yaml").read_text():       # aider-style flow: mapper -> architect -> editor
        env["BUNDLE_DIR"] = bundle
        env["AGENT_PROMPT"] = bundle / "sub_agents" / "harness_rules.md"
    return {k: str(v) for k, v in env.items()}


def run_task(task, split, env, logs, work):
    t0 = time.time()
    log = logs / f"{task}.log"
    e = {**os.environ, **env, "TASK": task, "BACKEND": "cloud", "FAST_WORK": str(work / task)}
    subprocess.run([str(ROOT / ".venv/bin/python"), "-u", str(ROOT / "notebooks/04-e4b-task.py")],
                   env=e, stdout=log.open("w"), stderr=subprocess.STDOUT, cwd=ROOT, timeout=40 * 60)
    text = log.read_text(errors="replace")
    stop = re.search(r"stopped: (\{.*?\})", text)
    stop = eval(stop.group(1)) if stop else {}          # printed dict from the Agent loop cell
    tests = re.search(r"tests: (\{.*?\})", text)
    grade = (work / task / "grade.txt")
    passed = grade.exists() and grade.read_text().startswith("✅")
    patch = work / task / "patch.diff"
    return dict(instance_id=task, split=split, passed=passed, calls=stop.get("steps"), minutes=stop.get("minutes"),
                submitted=stop.get("submitted"), stop=stop.get("reason"), tests=eval(tests.group(1)) if tests else None,
                patch_chars=len(patch.read_text()) if patch.exists() else 0, wall_min=round((time.time() - t0) / 60, 1),
                error=None if stop else text[-600:])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("bundle", type=Path)
    ap.add_argument("--splits", default="train,val")
    ap.add_argument("--par", type=int, default=6)
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    bundle = a.bundle.resolve()
    env = bundle_env(bundle)
    tasks = [(json.loads(ln)["instance_id"], s) for s in a.splits.split(",")
             for ln in (ROOT / "research/nav/data" / f"{s}.jsonl").read_text().splitlines() if ln.strip()]
    if a.only:
        tasks = [t for t in tasks if t[0] in a.only.split(",")]
    out = ROOT / "results" / "autoprompt" / f"{bundle.name}_{datetime.now():%Y%m%d_%H%M%S}"
    logs, work = out / "logs", Path("/tmp/fast_ap") / bundle.name
    logs.mkdir(parents=True)
    print(f"bundle={bundle.name} tasks={len(tasks)} par={a.par} out={out}", flush=True)
    res_file = out / "results.jsonl"
    rows = []
    with ThreadPoolExecutor(a.par) as pool:
        for r in pool.map(lambda t: run_task(*t, env, logs, work), tasks):
            rows.append(r)
            with res_file.open("a") as f:
                f.write(json.dumps(r) + "\n")
            print(f"{'PASS' if r['passed'] else 'fail'}  {r['instance_id']:22} {r['split']:5} calls={r['calls']} "
                  f"min={r['minutes']} stop={r['stop']} patch={r['patch_chars']}", flush=True)
    for s in sorted({r["split"] for r in rows}) + ["all"]:
        rs = [r for r in rows if s in ("all", r["split"])]
        n = sum(r["passed"] for r in rs)
        empty = sum(not r["patch_chars"] for r in rs)
        mins = [r["minutes"] or 0 for r in rs]
        print(f"{s:5} {n}/{len(rs)} pass  empty_patch={empty}  mean_min={sum(mins) / len(rs):.1f}  "
              f"submitted={sum(bool(r['submitted']) for r in rs)}")


if __name__ == "__main__":
    main()
