# Kaggle header for the multi-task eval (built by scripts/kaggle_eval.sh; driver = scripts/kaggle_eval_driver.py).
# Same as kaggle_fast_loop_header.py but: model picked by key (31b|e4b), no single TASK.
# Installs the competition wheelhouse, starts vLLM with the competition model, points the loop at it.
import atexit
import glob
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

MODEL_KEY = "__MODEL_KEY__"        # 31b | e4b | gold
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
WHEELHOUSE = None if MODEL_KEY == "gold" else find_dir("vllm*.whl")
TESTWHEELS = find_dir("annotated_doc*.whl")     # own dataset gemma4-eval-testwheels: deps missing from the competition wheels
MODEL_PATH = None if MODEL_KEY == "gold" else find_dir("config.json", f"{MODEL_KEY}-it-qat-w4a16")
print("competition:", COMP, "\nwheelhouse: ", WHEELHOUSE, "\nmodel:      ", MODEL_PATH, flush=True)

os.environ.update({
    "TASK_DATA_DIR": str(COMP),
    "FAST_WHEELS": f"{COMP / 'wheels'}:{TESTWHEELS}",   # no internet on L4: test env from these (":"-separated)
    "VLLM_WORKER_MULTIPROC_METHOD": "spawn",
    "VLLM_ENGINE_READY_TIMEOUT_S": "1200",
    "VLLM_NO_USAGE_STATS": "1",
    "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
    "TRANSFORMERS_NO_TF": "1",
})


if MODEL_KEY != "gold":          # gold = grade the gold patches, no model: CPU kernel, no wheelhouse/vLLM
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

    import torch                                                                         # noqa: E402
    from adk_submission import VllmConfig, VllmServer                                    # noqa: E402

    gpus = torch.cuda.device_count()
    server = VllmServer(VllmConfig(
        model=str(MODEL_PATH), host="127.0.0.1", port=8000,
        tool_call_parser="gemma4", reasoning_parser="gemma4", enable_auto_tool_choice=True,
        max_model_len=32768, gpu_memory_utilization=0.80,   # harness value; 0.90 OOMs on 4xL4 at sampler warmup
        dtype="bfloat16" if torch.cuda.is_bf16_supported() else "auto",
        tensor_parallel_size=1 if MODEL_KEY == "e4b" else (4 if gpus >= 4 else (2 if gpus >= 2 else 1)),
        default_chat_template_kwargs={"enable_thinking": True},
        startup_timeout=60 * 20,
    ))
    print(f"starting vLLM on {gpus} GPU(s)...", flush=True)
    server.start()
    atexit.register(server.stop)
    os.environ["LLM_URL"] = server.base_url
    print(f"vLLM ready: {server.base_url} (startup {time.time() - T0:.0f}s)", flush=True)
else:
    os.environ["LLM_URL"] = "http://127.0.0.1:1/v1"     # unused (GOLD=1), but makes loop_config pick the Kaggle settings


# ───────────────────────── embedded bundle + scripts/kaggle_eval_driver.py follow ─────────────────────────
