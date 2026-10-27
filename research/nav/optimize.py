"""Optimize the navigator instruction (seed_nav.md) with dspy.GEPA on Ollama Cloud (no local model).

Student = navigator.py ReAct agent, reflector = BACKEND model too (default cloud gemma4:31b).
Train = research/nav/data/train.jsonl, pick on val. Resumes from --log-dir. Never writes submission/ or prompts/.
Best instruction -> research/candidates/nav_<name>.md (lint: leak + tokens), then compare on val with:
  BACKEND=cloud .venv/bin/python research/nav/navigator.py --split val --threads 4 --instruction research/candidates/nav_<name>.md

Usage:
  BACKEND=cloud .venv/bin/python research/nav/optimize.py --max-metric-calls 20 --name smoke   # quick check
  BACKEND=cloud .venv/bin/python research/nav/optimize.py --max-metric-calls 300 --name v1
Env: REFLECT_MODEL = reflector model on the same endpoint (default gemma4:31b).
"""
import argparse
import json
import os
import subprocess
from pathlib import Path

import dspy

import navigator as nav

ROOT = nav.ROOT
CANDS = ROOT / "research" / "candidates"
RUNS = ROOT / "research" / "nav" / "gepa_runs"


class NavProgram(dspy.Module):
    """ReAct navigator that points the tools at the example's repo before each call (GEPA runs threads)."""

    def __init__(self, instruction):
        super().__init__()
        self.agent = nav.make_agent(instruction)

    def forward(self, issue, instance_id):
        nav.HERE.repo = nav.workspace(instance_id)
        return self.agent(issue=issue)


def examples(split):
    return [nav.example(r).with_inputs("issue", "instance_id") for r in nav.load_split(split)]


def metric(gold, pred, trace=None, pred_name=None, pred_trace=None):
    return nav.nav_metric(gold, pred, trace, pred_name, pred_trace)


def instructions(program):
    return {name: p.signature.instructions for name, p in program.named_predictors()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="v1")
    ap.add_argument("--max-metric-calls", type=int, default=300)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--minibatch", type=int, default=3)
    a = ap.parse_args()
    backend, model = nav.configure_lm()
    url = nav.BACKENDS[backend][0] if backend in nav.BACKENDS else os.environ["LLM_URL"]
    key = os.environ.get("OLLAMA_API_KEY", "EMPTY") if backend == "cloud" else "EMPTY"
    reflector = dspy.LM(f"openai/{os.environ.get('REFLECT_MODEL', 'gemma4:31b')}", api_base=url, api_key=key,
                        temperature=1.0, max_tokens=16000, cache=False)
    log_dir = RUNS / a.name
    if subprocess.run(["git", "check-ignore", "-q", str(log_dir)], cwd=ROOT).returncode:
        print(f"note: {log_dir} is not gitignored")
    train, val = examples("train"), examples("val")
    print(f"backend={backend} student={model} train={len(train)} val={len(val)} budget={a.max_metric_calls} log={log_dir}")

    gepa = dspy.GEPA(metric=metric, max_metric_calls=a.max_metric_calls, reflection_lm=reflector,
                     reflection_minibatch_size=a.minibatch, num_threads=a.threads, log_dir=str(log_dir),
                     track_stats=True, seed=0)
    best = gepa.compile(NavProgram(nav.SEED.read_text().strip()), trainset=train, valset=val)

    found = instructions(best)
    (log_dir / "best_instructions.json").write_text(json.dumps(found, indent=1))
    main_instr = next(v for k, v in found.items() if k.endswith("react"))
    CANDS.mkdir(exist_ok=True)
    out = CANDS / f"nav_{a.name}.md"
    out.write_text(main_instr.strip() + "\n")
    lint = subprocess.run([str(ROOT / ".venv" / "bin" / "python"), str(ROOT / "research" / "prompt_opt" / "optimize_prompt.py"),
                           "--lint", str(out)], capture_output=True, text=True)
    res = best.detailed_results
    print(f"val score: seed={res.val_aggregate_scores[0]:.3f} best={max(res.val_aggregate_scores):.3f} "
          f"candidates={len(res.candidates)} metric_calls={res.total_metric_calls}")
    print("best instruction ->", out, "| lint:", (lint.stdout + lint.stderr).strip()[-200:])


if __name__ == "__main__":
    main()
