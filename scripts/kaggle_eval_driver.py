# Parallel driver, appended after scripts/kaggle_eval_header.py + the constants block written by kaggle_eval.sh:
#   EVAL_ENV (budgets/sampling), TASKS ([[id, split], ...]), PAR, PROMPT_B64, MODS_B64 {gemma_agent.x: b64},
#   FAST_LOOP_B64, WORKER_B64.
# Up to PAR tasks run at once against the one vLLM server (it batches). Each task = its own subprocess
# (scripts/kaggle_eval_worker.py) with TASK/FAST_WORK env, so per-task module state cannot collide.
import base64 as _b64
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

os.environ.update(EVAL_ENV)
PKG, RES = Path("/tmp/eval_pkg"), Path("/tmp/eval_res")
(PKG / "gemma_agent").mkdir(parents=True, exist_ok=True)
RES.mkdir(exist_ok=True)
(PKG / "gemma_agent" / "__init__.py").write_text("")
for _name, _code in MODS_B64.items():
    (PKG / "gemma_agent" / f"{_name.split('.')[1]}.py").write_bytes(_b64.b64decode(_code))
(PKG / "fast_loop.py").write_bytes(_b64.b64decode(FAST_LOOP_B64))
(PKG / "worker.py").write_bytes(_b64.b64decode(WORKER_B64))
(PKG / "prompt.md").write_bytes(_b64.b64decode(PROMPT_B64))
for _rel, _code in BUNDLE_FILES_B64.items():              # aider-style flow bundle (SequentialAgent + sub_agents/)
    (PKG / "bundle" / _rel).parent.mkdir(parents=True, exist_ok=True)
    (PKG / "bundle" / _rel).write_bytes(_b64.b64decode(_code))
if BUNDLE_FILES_B64:
    os.environ["BUNDLE_DIR"] = str(PKG / "bundle")
ENV = {**os.environ, "AGENT_PROMPT": str(PKG / "prompt.md"), "EVAL_FAST_LOOP": str(PKG / "fast_loop.py"),
       "EVAL_RES": str(RES), "PYTHONPATH": str(PKG), "PYTHONUNBUFFERED": "1"}
RESULTS, TASK_OUT = OUT / "results.jsonl", OUT / "tasks"
RESULTS.write_text("")
lock = threading.Lock()


def run_one(i, task, split):
    t0 = time.time()
    (TASK_OUT / task).mkdir(parents=True, exist_ok=True)
    print(f"######## start [{i}/{len(TASKS)}] {task} ({split}) t+{(t0 - T0) / 60:.0f}min", flush=True)
    try:
        with open(TASK_OUT / task / "stdout.txt", "w") as log:
            subprocess.run([sys.executable, "-u", str(PKG / "worker.py"), task, split],
                           env={**ENV, "TASK": task, "FAST_WORK": f"/tmp/fast/{task}"},
                           stdout=log, stderr=subprocess.STDOUT, cwd="/tmp")
        r = json.loads((RES / f"{task}.json").read_text())
    except BaseException as e:                 # never let one task end the run
        r = {"instance_id": task, "split": split, "passed": False, "stop_reason": "crash", "error": repr(e)}
    with lock, open(RESULTS, "a") as f:
        f.write(json.dumps(r) + "\n")
    print(f"######## done  {task} {'PASS' if r.get('passed') else 'FAIL'} {json.dumps(r)[:400]}", flush=True)


print(f"=== eval: {len(TASKS)} tasks, PAR={PAR}, env {EVAL_ENV}", flush=True)
with ThreadPoolExecutor(PAR) as pool:
    list(pool.map(lambda a: run_one(*a), [(i, t, s) for i, (t, s) in enumerate(TASKS, 1)]))
print(f"=== done in {(time.time() - T0) / 60:.0f} min", flush=True)
