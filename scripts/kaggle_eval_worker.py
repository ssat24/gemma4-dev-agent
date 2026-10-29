# One-task worker for the Kaggle eval (written to /tmp by scripts/kaggle_eval_driver.py, run as a subprocess per task).
# Runs the unchanged cells of notebooks/03-fast-loop.py (agent loop, patch, grade) with this process's env
# (TASK, FAST_WORK, LLM_URL, budgets ... set by the driver), writes the result record to $EVAL_RES/<task>.json
# and the run files to /kaggle/working/tasks/<task>/.
import json
import os
import shutil
import sys
import time
import traceback
from pathlib import Path

task, split = sys.argv[1], sys.argv[2]
FAST_LOOP_SRC = Path(os.environ["EVAL_FAST_LOOP"]).read_text()
CELLS = {c.split("\n", 1)[0].strip(): c for c in FAST_LOOP_SRC.split("# %%")[1:]}


def cell(g, title):
    code = "# %%" + next(c for t, c in CELLS.items() if t.startswith(title))
    exec(compile(code, "03-fast-loop.py", "exec"), g)


t0 = time.time()
rec = dict(instance_id=task, split=split, passed=False, tool_calls=None, turns=None, minutes=None,
           stop_reason=None, patch_chars=None, error=None)
g = {"__name__": "__main__"}
try:
    for title in ("Setup", "System prompt", "Tools", "Task + workspace", "Agent"):   # definitions only
        cell(g, title)
    cell(g, "Load task")
    cell(g, "Agent:")
    try:
        cell(g, "Agent loop")
    except Exception:
        rec["error"] = "loop: " + traceback.format_exc()[-1500:]
    agent = g["agent"]
    if agent:
        rec.update(tool_calls=agent.steps, turns=agent.turns,
                   minutes=round((time.time() - agent.started) / 60, 1) if agent.started else 0.0,
                   stop_reason="submitted" if agent.done else (agent.out_of_budget() or (
                       "context_overflow" if "maximum context length" in (rec["error"] or "") else "error")))
    else:
        rec["stop_reason"] = "gold"       # GOLD=1: gold patch graded, no model
    cell(g, "Patch")
    rec["patch_chars"] = len(g["patch"])
    cell(g, "Grade")                      # also writes grade.txt; Langfuse is off on Kaggle
    rec["passed"] = bool(g["passed"])
except BaseException:
    rec["error"] = (rec["error"] or "") + " | " + traceback.format_exc()[-1500:]
    rec["stop_reason"] = rec["stop_reason"] or "crash"
rec["wall_minutes"] = round((time.time() - t0) / 60, 1)
work = Path(os.environ["FAST_WORK"])
dest = Path("/kaggle/working/tasks") / task
dest.mkdir(parents=True, exist_ok=True)
for name in ("run_log.json", "patch.diff", "grade.txt", "trace.json"):
    if (work / name).exists():
        shutil.copy(work / name, dest / name)
(Path(os.environ["EVAL_RES"]) / f"{task}.json").write_text(json.dumps(rec))
shutil.rmtree(work, ignore_errors=True)   # keep /tmp small: one repo + venv per task
