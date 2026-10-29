# Kaggle script for research/nav/navigator.py (built by scripts/kaggle_nav.sh).
# Installs the competition wheelhouse, starts vLLM with the E4B small model, runs the nav benchmark against it.
import atexit
import glob
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

SPLIT, THREADS = "__SPLIT__", "__THREADS__"
T0 = time.time()
OUT = Path("/kaggle/working")
INPUT = Path("/kaggle/input")


def find_dir(marker, must_contain=""):
    """First folder under /kaggle/input holding `marker` (mount paths differ between kernel types)."""
    for p in sorted(INPUT.rglob(marker)):
        if must_contain in str(p):
            return p.parent
    subprocess.run(f"find {INPUT} -maxdepth 6 -type d | head -60", shell=True)   # show layout to debug
    raise FileNotFoundError(f"{marker} ({must_contain}) not found under {INPUT}")


COMP = find_dir("tasks.jsonl")
WHEELHOUSE = find_dir("vllm*.whl")
MODEL_PATH = find_dir("config.json", "e4b-it-qat-w4a16")
print("competition:", COMP, "\nwheelhouse: ", WHEELHOUSE, "\nmodel:      ", MODEL_PATH, flush=True)

os.environ.update({
    "TASK_DATA_DIR": str(COMP),
    "VLLM_WORKER_MULTIPROC_METHOD": "spawn",
    "VLLM_ENGINE_READY_TIMEOUT_S": "1200",
    "VLLM_NO_USAGE_STATS": "1",
    "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
    "TRANSFORMERS_NO_TF": "1",
})


def save_outputs():
    """Copy run files into /kaggle/working, even if the loop crashed."""
    for name in sorted(Path("/tmp/navrepo/results/nav").glob("*/results.jsonl")):
        shutil.copy(name, OUT / "results.jsonl")


atexit.register(save_outputs)

# Wheelhouse: Kaggle strips '+' from '+cu128' wheel names; restore it so pip accepts them.
for pth in glob.glob("/usr/local/lib/python*/*-packages/*cutlass*.pth"):
    os.unlink(pth)
whl_dir = Path("/tmp/wheelhouse")
whl_dir.mkdir(exist_ok=True)
for w in WHEELHOUSE.glob("*.whl"):
    if "cutlass" in w.name.lower():
        continue
    name = w.name.replace("cu128", "+cu128") if "cu128" in w.name and "+" not in w.name else w.name
    if not (whl_dir / name).exists():
        os.symlink(w, whl_dir / name)
print("installing wheelhouse...", flush=True)
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--no-deps", "--force-reinstall",
                *map(str, sorted(whl_dir.glob("*.whl")))], check=True)

# dspy is not in the wheelhouse (no internet): own dataset shashisatyam/gemma4-nav-dspy-wheels, installed into its own dir
DSPY_WHEELS = find_dir("dspy-*.whl")
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--no-index", "--find-links", str(DSPY_WHEELS),
                "--target", "/tmp/dspy_site", "dspy==3.4.0"], check=True)

import torch                                                                         # noqa: E402
from adk_submission import VllmConfig, VllmServer                                    # noqa: E402

gpus = torch.cuda.device_count()
server = VllmServer(VllmConfig(
    model=str(MODEL_PATH), host="127.0.0.1", port=8000,
    tool_call_parser="gemma4", reasoning_parser="gemma4", enable_auto_tool_choice=True,
    max_model_len=32768, gpu_memory_utilization=0.90,    # E4B (~11 GB) fits one L4; no tensor parallel needed
    dtype="bfloat16" if torch.cuda.is_bf16_supported() else "auto",
    tensor_parallel_size=1,
    default_chat_template_kwargs={"enable_thinking": True},
    startup_timeout=60 * 20,
))
print(f"starting vLLM on {gpus} GPU(s)...", flush=True)
t_vllm = time.time()
server.start()
atexit.register(server.stop)
os.environ["LLM_URL"] = server.base_url
print(f"vLLM ready: {server.base_url} (startup {time.time() - t_vllm:.0f}s)", flush=True)


# Served model name (first listed), for navigator's kaggle backend
import json                                                                          # noqa: E402
import urllib.request                                                                # noqa: E402
with urllib.request.urlopen(server.base_url.rstrip("/") + "/models") as r:
    os.environ["LLM_MODEL"] = json.load(r)["data"][0]["id"]
print("model id:", os.environ["LLM_MODEL"], flush=True)

# Fake repo checkout: navigator.py derives ROOT from its own path; data/ = competition mount (snapshots/<id>.tgz)
import base64, io, tarfile                                                           # noqa: E402,E401
REPO = Path("/tmp/navrepo")
shutil.rmtree(REPO, ignore_errors=True)
REPO.mkdir(parents=True)
BUNDLE = "__BUNDLE__"      # research/nav/{navigator.py,seed_nav.md,data/val.jsonl} + submission/skills/repo-ast
tarfile.open(fileobj=io.BytesIO(base64.b64decode(BUNDLE)), mode="r:gz").extractall(REPO, filter="data")
os.symlink(COMP, REPO / "data")
print("snapshots:", len(list((COMP / "snapshots").glob("*.tgz"))), flush=True)

t_nav = time.time()
env = {**os.environ, "PYTHONPATH": "/tmp/dspy_site", "NAV_WORK": "/tmp/nav"}
with open(OUT / "nav_stdout.txt", "w") as log:
    p = subprocess.Popen([sys.executable, str(REPO / "research/nav/navigator.py"), "--split", SPLIT, "--threads", THREADS],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    for line in p.stdout:
        print(line, end="", flush=True)
        log.write(line)
    p.wait()
print(f"navigator exit {p.returncode}; nav {time.time() - t_nav:.0f}s; total {time.time() - T0:.0f}s", flush=True)
