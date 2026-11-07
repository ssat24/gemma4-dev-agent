"""GEPA prompt optimisation for the small-track agent (DSPy GEPA).

What GEPA evolves: the prompt body in bundles/base/prompts/harness_rules.md (the instruction of one dspy.Predict).
What the metric does: write the candidate prompt into a temp copy of the bundle, run ONE easy task with the
local MLX backend (run_local.py), return pass/fail as the score and the failing test output as feedback.
Reflection (GEPA's rewrite step) uses the cloud 31B via the OpenAI-compatible Ollama endpoint (text only).

Budget (default): max_metric_calls = 28 task runs (4 passes over the 7 tasks). Each run is 1-3 min on the laptop, one at a time.
Keys: OLLAMA_API_KEY from .env (never printed). Nothing is committed from results/.

Usage: .venv/bin/python research/automl_small/gepa_prompt.py [--budget 20] [--tasks research/tasks/small_easy.txt]
Writes: research/automl_small/gepa/best_prompt.md (the best candidate found), gepa/run.log.
Does NOT touch bundles/base or BASELINE_E4B_MLX.txt. A KEEP still needs automl.py (+2 rule) on a candidate dir.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import dspy

ROOT = Path(__file__).resolve().parents[2]
AUTO = ROOT / "research/automl_small"
BASE = AUTO / "bundles/base"
WORK = AUTO / "gepa/work"
OUT = AUTO / "gepa"
PROMPT_REL = Path("prompts/harness_rules.md")


def load_env_key(name):
    """Read one key from .env without printing it."""
    if os.environ.get(name):
        return os.environ[name]
    p = ROOT / ".env"
    for line in p.read_text(errors="replace").splitlines():
        k, _, v = line.partition("=")
        if k.strip() == name:
            return v.strip().strip('"').strip("'")
    sys.exit(f"{name} not set in .env")


def run_one_task(prompt_text, task):
    """Copy the base bundle, swap the prompt body, run one task locally. Returns (passed, feedback)."""
    key = hashlib.sha1((prompt_text + task).encode()).hexdigest()[:10]   # unique per (prompt, task): parallel calls must not share a folder
    cand = WORK / f"{key}"
    shutil.rmtree(cand, ignore_errors=True)
    shutil.copytree(BASE, cand)
    (cand / PROMPT_REL).write_text(prompt_text)
    tasks = WORK / f"{key}.{task}.txt"
    tasks.write_text(task + "\n")
    subprocess.run([str(ROOT / ".venv/bin/python"), str(AUTO / "run_local.py"), str(cand),
                    "--tasks", str(tasks), "--backend", "local-mlx"],
                   capture_output=True, text=True, cwd=ROOT)
    run = sorted((ROOT / "results/automl_small").glob(f"{cand.name}_*"))[-1]
    row = json.loads((run / "results.jsonl").read_text().splitlines()[-1])
    log = (run / "logs" / f"{task}.log").read_text(errors="replace")
    fails = re.findall(r"^FAILED (\S+) - (.*)$", log, flags=re.M)
    if row["passed"]:
        feedback = f"{task}: PASS in {row['calls']} calls."
    else:
        detail = "; ".join(f"{t}: {m[:160]}" for t, m in fails[:3]) or f"stop={row['stop']}, patch={row['patch_chars']} chars"
        feedback = (f"{task}: FAIL after {row['calls']} calls (stop={row['stop']}). {detail}. "
                    f"Patch chars={row['patch_chars']}.")
    return bool(row["passed"]), feedback


class AgentProgram(dspy.Module):
    """One Predict whose instruction is the prompt GEPA evolves. forward() runs the real agent."""

    def __init__(self, seed_prompt):
        super().__init__()
        self.step = dspy.Predict(dspy.Signature("task_id -> passed", instructions=seed_prompt))

    def forward(self, task_id):
        passed, feedback = run_one_task(self.step.signature.instructions, task_id)
        return dspy.Prediction(passed=passed, feedback=feedback)


def metric(gold, pred, trace=None, pred_name=None, pred_trace=None):
    ok = bool(getattr(pred, "passed", False))
    fb = getattr(pred, "feedback", "")
    score = 1.0 if ok else 0.0
    with (OUT / "run.log").open("a") as f:
        f.write(f"{gold.task_id}\t{score}\t{fb}\n")
    return dspy.Prediction(score=score, feedback=fb)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=int, default=28, help="max task runs (metric calls); 28 = 4 passes over 7 tasks")
    ap.add_argument("--tasks", type=Path, default=AUTO.parent.parent / "research/tasks/small_easy.txt")
    a = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    seed = (BASE / PROMPT_REL).read_text()
    ids = [t.strip() for t in a.tasks.read_text().splitlines() if t.strip()]
    trainset = [dspy.Example(task_id=t).with_inputs("task_id") for t in ids]

    key = load_env_key("OLLAMA_API_KEY")
    reflection_lm = dspy.LM("openai/gemma4:31b", api_base="https://ollama.com/v1", api_key=key, max_tokens=8192)
    optimizer = dspy.GEPA(metric=metric, reflection_lm=reflection_lm, max_metric_calls=a.budget,
                          track_stats=True, seed=0, num_threads=1)   # one task at a time: one local model
    program = AgentProgram(seed)
    best = optimizer.compile(program, trainset=trainset, valset=trainset)
    best_text = best.step.signature.instructions
    (OUT / "best_prompt.md").write_text(best_text)
    print(f"wrote {OUT / 'best_prompt.md'} ({len(best_text)} chars). Scores log: {OUT / 'run.log'}")


if __name__ == "__main__":
    main()
