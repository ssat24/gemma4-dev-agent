"""Kaggle GPU kernel: serve gemma-4-E4B W4A16 in vLLM, compare BASE vs +ADAPTER on agent prompts.

Pass = for the adapter, (a) reasoning present, (b) a real tool call with valid args for one of our 6 tools,
(c) no tool-call text leaked into content. Also compares against base (must not be worse).
Output: /kaggle/working/vllm_check.json + printed table. Adapter dir found under /kaggle/input.
"""
import glob, json, os, re, signal, subprocess, sys, time, urllib.request

MODEL = "google/gemma-4-E4B-it-qat-w4a16-ct"
V = os.environ.get("VENV", "/tmp/v")  # venv outside /kaggle/working so the kernel output stays small
OUT = os.environ.get("OUT", "/kaggle/working")
os.makedirs(OUT, exist_ok=True)
# Remote run (L4/A100 box): ADAPTER_DIR=/path/to/adapter ATTEMPTS=auto DTYPE=auto OUT=./out python3 vllm_check.py
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "uv"], check=True)
subprocess.run(["uv", "venv", V, "--python", "3.12"], check=True)
subprocess.run(["uv", "pip", "install", "--python", f"{V}/bin/python", "vllm", "openai"], check=True)

adapter = os.environ.get("ADAPTER_DIR") or os.path.dirname(glob.glob("/kaggle/input/**/adapter_model.safetensors", recursive=True)[0])
print("adapter dir", adapter, os.listdir(adapter))
ngpu = int(subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True).stdout.count("GPU "))
print(subprocess.run(["nvidia-smi", "--query-gpu=name,compute_cap", "--format=csv"], capture_output=True, text=True).stdout)
help_txt = subprocess.run([f"{V}/bin/vllm", "serve", "--help=all"], capture_output=True, text=True).stdout
print("HELP attention lines:", [l.strip() for l in help_txt.splitlines() if "attention" in l.lower()][:20])
HAS_FLAG = "--attention-backend" in help_txt
NOISE = re.compile(r"Attempted to load weight|no matching PunicaWrapper")

# Rules (HARNESS_README 3.1): TP=4 on L4, util 0.80, max_model_len 32768, LoRA rank<=128. T4 has no bf16 -> float16.
# T4 (cc 7.5) has 64 KB shared mem; default TRITON_ATTN kernel for Gemma4 head_dim 512 needs 96 KB -> try other paths.
ATTEMPTS = [("flex", "FLEX_ATTENTION", []), ("triton_eager", "TRITON_ATTN", ["--enforce-eager"]),
            ("sdpa", "TORCH_SDPA", []), ("xformers", "XFORMERS", [])]
if os.environ.get("ATTEMPTS") == "auto":  # faithful run: default backend, like the competition harness
    ATTEMPTS = [("auto", "auto", [])]
srv = None
for name, backend, extra in ATTEMPTS:
    cmd = [f"{V}/bin/vllm", "serve", MODEL, "--port", "8000", "--max-model-len", "32768",
           "--tensor-parallel-size", str(ngpu), "--enable-lora", "--max-lora-rank", "128", "--max-loras", "8",
           "--lora-modules", f"smith={adapter}", "--enable-auto-tool-choice", "--tool-call-parser", "gemma4",
           "--reasoning-parser", "gemma4", "--default-chat-template-kwargs", '{"enable_thinking": true}',
           "--gpu-memory-utilization", "0.80", "--dtype", os.environ.get("DTYPE", "float16")] + extra
    env = dict(os.environ)
    if backend == "auto": pass
    elif HAS_FLAG: cmd += ["--attention-backend", backend]
    else: env["VLLM_ATTENTION_BACKEND"] = backend
    logp = f"{OUT}/server_{name}.log"
    print(f"=== attempt {name}: backend={backend} extra={extra} flag={HAS_FLAG}", flush=True)
    srv = subprocess.Popen(cmd, stdout=open(logp, "w"), stderr=subprocess.STDOUT, env=env, start_new_session=True)
    ok = False
    for _ in range(90):  # up to 15 min
        try:
            urllib.request.urlopen("http://127.0.0.1:8000/v1/models", timeout=3); ok = True; break
        except Exception:
            if srv.poll() is not None: break
            time.sleep(10)
    if ok:
        print("server up with", name); break
    lines = [l for l in open(logp, errors="replace").read().splitlines() if not NOISE.search(l)]
    open(logp, "w").write("\n".join(lines) + "\n")  # strip noise so the saved log is small
    print(f"attempt {name} FAILED; log tail:\n" + "\n".join(lines[-12:]), flush=True)
    try: os.killpg(srv.pid, signal.SIGKILL)
    except Exception: pass
    srv = None
    time.sleep(15)  # let GPU memory free
if srv is None:
    print("ALL ATTEMPTS FAILED"); sys.exit(1)

from openai import OpenAI
c = OpenAI(base_url="http://127.0.0.1:8000/v1", api_key="x")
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
for model in (MODEL, "smith"):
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
