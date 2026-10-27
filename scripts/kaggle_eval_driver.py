# Multi-task driver, appended after scripts/kaggle_eval_header.py + the constants block written by kaggle_eval.sh:
#   EVAL_ENV (budgets/sampling), TASKS ([[id, split], ...]), PROMPT_B64, MODS_B64 {gemma_agent.x: b64}, FAST_LOOP_B64.
# Per task: fresh config + workspace, then the unchanged cells of notebooks/03-fast-loop.py (agent loop, patch, grade).
import base64 as _b64
import io
import json
import shutil
import time
import traceback
import types as _types
from contextlib import redirect_stdout

os.environ.update(EVAL_ENV)
os.environ["AGENT_PROMPT"] = "/tmp/agent_prompt.md"
Path(os.environ["AGENT_PROMPT"]).write_bytes(_b64.b64decode(PROMPT_B64))
FAST_LOOP_SRC = _b64.b64decode(FAST_LOOP_B64).decode()
CELLS = {c.split("\n", 1)[0].strip(): c for c in FAST_LOOP_SRC.split("# %%")[1:]}
RESULTS, TASK_OUT = OUT / "results.jsonl", OUT / "tasks"
RESULTS.write_text("")


def load_modules(task):
    """(Re)exec the embedded gemma_agent modules: config reads TASK/FAST_WORK from env at import time."""
    os.environ.update(TASK=task, FAST_WORK=f"/tmp/fast/{task}")
    pkg = sys.modules.setdefault("gemma_agent", _types.ModuleType("gemma_agent"))
    pkg.__path__ = []
    for name, code in MODS_B64.items():                    # import order: tracing needs config
        mod = sys.modules.get(name) or _types.ModuleType(name)
        sys.modules[name] = mod
        setattr(pkg, name.split(".")[1], mod)
        exec(compile(_b64.b64decode(code), name, "exec"), mod.__dict__)


def cell(g, title):
    code = "# %%" + next(c for t, c in CELLS.items() if t.startswith(title))
    exec(compile(code, "03-fast-loop.py", "exec"), g)


def run_task(task, split):
    t0 = time.time()
    rec = dict(instance_id=task, split=split, passed=False, tool_calls=None, turns=None, minutes=None,
               stop_reason=None, patch_chars=None, error=None)
    g = {"__name__": "__main__"}
    try:
        load_modules(task)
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
        cell(g, "Grade")                    # also writes grade.txt; Langfuse is off on Kaggle
        rec["passed"] = bool(g["passed"])
    except Exception:
        rec["error"] = (rec["error"] or "") + " | " + traceback.format_exc()[-1500:]
        rec["stop_reason"] = rec["stop_reason"] or "crash"
    rec["wall_minutes"] = round((time.time() - t0) / 60, 1)
    work = Path(os.environ["FAST_WORK"])
    dest = TASK_OUT / task
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("run_log.json", "patch.diff", "grade.txt", "trace.json"):
        if (work / name).exists():
            shutil.copy(work / name, dest / name)
    with open(RESULTS, "a") as f:
        f.write(json.dumps(rec) + "\n")
    shutil.rmtree(work, ignore_errors=True)    # keep /tmp small: one repo + venv per task
    return rec


print(f"=== eval: {len(TASKS)} tasks, env {EVAL_ENV}", flush=True)
for i, (task, split) in enumerate(TASKS, 1):
    print(f"\n######## [{i}/{len(TASKS)}] {task} ({split}) ########", flush=True)
    try:
        r = run_task(task, split)
    except BaseException as e:                 # never let one task end the run
        r = {"instance_id": task, "split": split, "passed": False, "stop_reason": "crash", "error": repr(e)}
        with open(RESULTS, "a") as f:
            f.write(json.dumps(r) + "\n")
    print(f"######## RESULT {json.dumps(r)[:600]}", flush=True)
print(f"=== done in {(time.time() - T0) / 60:.0f} min", flush=True)
