"""Kaggle L4 kernel (competition-linked, no internet): serve E4B W4A16 with the COMPETITION vLLM wheelhouse,
compare BASE vs +LoRA adapter 'smith' on agent prompts. Mirrors harness config (HARNESS_README 3.1):
max_model_len 32768, gpu_mem 0.80, LoRA rank<=128, gemma4 parsers, enable_thinking. TP tries ngpu then 1.
Pass = adapter: reasoning present on all steps, tool calls parse for our 6 tools, no tool-call text in content, not worse than base.
Output: /kaggle/working/vllm_check.json + server_*.log (noise stripped)."""
import glob, json, os, re, signal, subprocess, sys, time, urllib.request
from pathlib import Path

T0 = time.time()
OUT = "/kaggle/working"
INPUT = Path("/kaggle/input")

def find_dir(marker, must_contain=""):
    for p in sorted(INPUT.rglob(marker)):
        if must_contain in str(p):
            return p.parent
    subprocess.run(f"find {INPUT} -maxdepth 6 -type d | head -60", shell=True)
    raise FileNotFoundError(f"{marker} ({must_contain}) not found under {INPUT}")

WHEELHOUSE = find_dir("vllm*.whl")
MODEL_PATH = find_dir("config.json", "e4b-it-qat-w4a16")
ADAPTER = find_dir("adapter_model.safetensors", "gemma4-e4b-adapter-smith")  # NOT the competition sample adapter (31B, hidden 5376)
MODEL_PATH_STR = str(MODEL_PATH)
print("wheelhouse:", WHEELHOUSE, "\nmodel:", MODEL_PATH, "\nadapter:", ADAPTER, os.listdir(ADAPTER), flush=True)

os.environ.update({"VLLM_WORKER_MULTIPROC_METHOD": "spawn", "VLLM_ENGINE_READY_TIMEOUT_S": "1200",
                   "VLLM_NO_USAGE_STATS": "1", "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True", "TRANSFORMERS_NO_TF": "1"})
for pth in glob.glob("/usr/local/lib/python*/*-packages/*cutlass*.pth"):
    os.unlink(pth)
whl_dir = Path("/tmp/wheelhouse"); whl_dir.mkdir(exist_ok=True)
for w in WHEELHOUSE.glob("*.whl"):
    if "cutlass" in w.name.lower():
        continue
    name = w.name.replace("cu128", "+cu128") if "cu128" in w.name and "+" not in w.name else w.name
    if not (whl_dir / name).exists():
        os.symlink(w, whl_dir / name)
print("installing wheelhouse...", flush=True)
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--no-deps", "--force-reinstall", *map(str, sorted(whl_dir.glob("*.whl")))], check=True)
import torch
ngpu = torch.cuda.device_count()
print("GPUs:", ngpu, [torch.cuda.get_device_name(i) + str(torch.cuda.get_device_capability(i)) for i in range(ngpu)], "bf16:", torch.cuda.is_bf16_supported())
import vllm; print("vllm", vllm.__version__, flush=True)
NOISE = re.compile(r"Attempted to load weight|no matching PunicaWrapper")
dtype = "bfloat16" if torch.cuda.is_bf16_supported() else "auto"

srv = None
for tp in dict.fromkeys([ngpu, 1]):
    cmd = [sys.executable, "-m", "vllm.entrypoints.cli.main", "serve", MODEL_PATH_STR, "--served-model-name", MODEL_PATH_STR,
           "--port", "8000", "--max-model-len", "32768", "--tensor-parallel-size", str(tp),
           "--enable-lora", "--max-lora-rank", "128", "--max-loras", "8", "--lora-modules", f"smith={ADAPTER}",
           "--enable-auto-tool-choice", "--tool-call-parser", "gemma4", "--reasoning-parser", "gemma4",
           "--default-chat-template-kwargs", '{"enable_thinking": true}', "--gpu-memory-utilization", "0.80", "--dtype", dtype]
    logp = f"{OUT}/server_tp{tp}.log"
    print(f"=== attempt tp={tp}", flush=True)
    srv = subprocess.Popen(cmd, stdout=open(logp, "w"), stderr=subprocess.STDOUT, start_new_session=True)
    ok = False
    for _ in range(120):
        try:
            urllib.request.urlopen("http://127.0.0.1:8000/v1/models", timeout=3); ok = True; break
        except Exception:
            if srv.poll() is not None: break
            time.sleep(10)
    if ok:
        print(f"server up tp={tp} after {time.time()-T0:.0f}s", flush=True); break
    lines = [l for l in open(logp, errors="replace").read().splitlines() if not NOISE.search(l)]
    open(logp, "w").write("\n".join(lines) + "\n")
    print(f"attempt tp={tp} FAILED; tail:\n" + "\n".join(lines[-15:]), flush=True)
    try: os.killpg(srv.pid, signal.SIGKILL)
    except Exception: pass
    srv = None; time.sleep(15)
if srv is None:
    print("ALL ATTEMPTS FAILED"); sys.exit(1)

import urllib.request as _ur
from types import SimpleNamespace as _NS
def _wrap(d):
    if isinstance(d, dict):
        o = _NS(**{k: _wrap(v) for k, v in d.items()}); o.model_dump = lambda d=d: d
        o.model_extra = {k: v for k, v in d.items() if k in ("reasoning_content", "reasoning")}
        return o
    if isinstance(d, list): return [_wrap(x) for x in d]
    return d
class _Completions:
    def create(self, **kw):
        req = _ur.Request("http://127.0.0.1:8000/v1/chat/completions", data=json.dumps(kw).encode(),
                          headers={"Content-Type": "application/json", "Authorization": "Bearer x"})
        return _wrap(json.loads(_ur.urlopen(req, timeout=900).read()))
c = _NS(chat=_NS(completions=_Completions()))  # urllib client: no `openai` package needed (no internet on L4)
def T(name, desc, props, req):
    return {"type": "function", "function": {"name": name, "description": desc,
            "parameters": {"type": "object", "properties": props, "required": req}}}
S = {"type": "string"}; I = {"type": "integer"}
TOOLS = [T("run_command", "Run a shell command in /workspace", {"command": S}, ["command"]),
         T("read_file", "Read file lines (max 150)", {"filepath": S, "start_line": I, "end_line": I}, ["filepath"]),
         T("edit_file", "Replace old_string with new_string in a file", {"filepath": S, "old_string": S, "new_string": S}, ["filepath", "old_string", "new_string"]),
         T("write_file", "Create or overwrite a file", {"filepath": S, "content": S}, ["filepath", "content"]),
         T("get_status", "Budget and patch status", {}, []),
         T("submit_patch", "Submit the diff", {}, [])]
NAMES = {t["function"]["name"] for t in TOOLS}
SYS = "You are an autonomous software engineer. Fix the issue in /workspace with few tool calls, then call submit_patch."
TASKS = [
 "Repository acme/textutils. Issue: `slugify('Hello  World')` returns 'hello--world' but should return 'hello-world'. Find and fix it.",
 "Repository acme/dates. Issue: `parse_iso('2024-02-30')` raises a confusing KeyError instead of ValueError. Fix it.",
 "Repository acme/cache. Issue: LRUCache.get does not refresh recency, so hot keys get evicted. Fix it.",
 "Repository acme/cli. Issue: `--verbose` flag is ignored when passed after the subcommand. Fix it.",
]
FAKE = {"run_command": "src/textutils/slug.py\nsrc/textutils/__init__.py\ntests/test_slug.py",
        "read_file": "     1\timport re\n     2\tdef slugify(s):\n     3\t    return re.sub(r'[^a-z0-9]', '-', s.lower())\n"}

def leaked(txt): return any(k in (txt or "") for k in ("<|tool_call", "tool_call|>", "call:run_command", "call:read_file", "<|channel"))
def step(model, msgs):
    r = c.chat.completions.create(model=model, messages=msgs, tools=TOOLS, temperature=0.2, max_tokens=3000)
    m = r.choices[0].message
    rc = getattr(m, "reasoning_content", None) or getattr(m, "reasoning", None) or (m.model_extra or {}).get("reasoning_content") or (m.model_extra or {}).get("reasoning")
    tc = m.tool_calls or []
    ok_calls = []
    for t in tc:
        try: a = json.loads(t.function.arguments); ok_calls.append(t.function.name in NAMES and isinstance(a, dict))
        except Exception: ok_calls.append(False)
    return m, {"reasoning": bool(rc), "n_calls": len(tc), "calls_valid": bool(ok_calls) and all(ok_calls),
               "leak": leaked(m.content), "content_len": len(m.content or ""), "finish": r.choices[0].finish_reason}

results = {}
for model in (MODEL_PATH_STR, "smith"):
    rows = []
    for task in TASKS:
        msgs = [{"role": "system", "content": SYS}, {"role": "user", "content": task}]
        for turn in range(3):  # 3 agent steps with fake tool output
            m, info = step(model, msgs); info.update(task=task[:40], turn=turn); rows.append(info)
            if not m.tool_calls: break
            msgs.append({"role": "assistant", "content": m.content or "", "tool_calls": [t.model_dump() for t in m.tool_calls]})
            for t in m.tool_calls:
                msgs.append({"role": "tool", "tool_call_id": t.id, "content": FAKE.get(t.function.name, "ok")})
    results[model] = rows
    n = len(rows)
    print(f"== {model}: steps {n} reasoning {sum(r['reasoning'] for r in rows)} calls_valid {sum(r['calls_valid'] for r in rows)} leak {sum(r['leak'] for r in rows)} no_call {sum(r['n_calls']==0 for r in rows)}")
json.dump(results, open(f"{OUT}/vllm_check.json", "w"), indent=1)
os.killpg(srv.pid, signal.SIGKILL)
