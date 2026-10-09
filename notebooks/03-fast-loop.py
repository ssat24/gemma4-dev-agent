# %% Config
# Fast dev loop: Gemma 4 solves one task directly on this machine. No Docker, no swegemma.
# Model: Ollama Cloud gemma4:31b (needs OLLAMA_API_KEY). Kaggle: scripts/kaggle_fast_loop.sh sets LLM_URL (vLLM).
# Ollama is not the competition W4A16 build: use for fast iteration, confirm on Kaggle.
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pandas as pd
from openai import OpenAI

ROOT = Path(__file__).resolve().parents[1] if "__file__" in globals() else Path.cwd().resolve().parent
for _ln in (ROOT / ".env").read_text().splitlines() if (ROOT / ".env").exists() else []:
    if "=" in _ln and not _ln.lstrip().startswith("#"):  # repo .env (gitignored): keys for Jupyter kernels
        os.environ.setdefault(*(x.strip().strip('"') for x in _ln.split("=", 1)))

TASK = os.environ.get("TASK", "fastapi_14786")
ON_KAGGLE = bool(os.environ.get("LLM_URL"))  # set by kaggle/fast_loop/header.py
URL = os.environ.get("LLM_URL") or "https://ollama.com/v1"
API_KEY = "EMPTY" if ON_KAGGLE else os.environ["OLLAMA_API_KEY"]
MODEL = os.environ.get("LLM_MODEL") or (None if ON_KAGGLE else "gemma4:31b")  # None = first model listed
EXTRA = {} if ON_KAGGLE else {"reasoning_effort": "high"}  # Ollama: thinking on (vLLM: chat template does it)
RETRIES = 8                         # hosted APIs return random 5xx; client retries with backoff
MAX_STEPS = 40                      # tool calls per run
CMD_TIMEOUT = 120                   # seconds per run_command
MAX_OUT = 5000                      # chars of stdout/stderr kept (same as harness)
MAX_TOKENS = 16384
GRADE_WITH_GOLD = False             # True = grade the gold patch instead (sanity check, model not used)

DATA_DIR = Path(os.environ.get("TASK_DATA_DIR", ROOT / "data"))
WORK = Path(os.environ.get("FAST_WORK", ROOT / "build" / "fast" / TASK))
REPO = WORK / "repo"
VENV = WORK / ".venv"
WHEELS = os.environ.get("FAST_WHEELS")       # offline wheel dir for the test env (None = use uv + PyPI)

# %% System prompt (edit here, re-run this cell + Agent cells)
# Generic rules only. No task hints. Later copy to submission/prompts/system.md.
SYSTEM = """You are a software engineer fixing an issue in a Python repository.
The repository is the current directory. All file paths are relative to the repository root.

Work in this order:
1. Read the issue. Note any file, function or error it names.
2. Find the relevant code (run_command with grep, or read_file). Read it before editing.
3. Reproduce the problem with a small script or an existing test.
4. Make the smallest change that fixes the root cause. Do not edit tests to make them pass.
5. Run the existing tests for the code you changed.
6. Call submit_patch when done.

Use tools for every step. Keep tool output short (use grep, head, -q flags)."""

# %% Load task
tasks = pd.read_json(DATA_DIR / "tasks.jsonl", lines=True)
row = tasks.set_index("instance_id").loc[TASK]
print(TASK, row.repo, row.base_commit)
print(row.problem_statement[:500])


# %% Workspace: fresh repo copy (re-run before a new agent run)
def sh(cmd, cwd=REPO, timeout=600):
    return subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True, timeout=timeout)


shutil.rmtree(REPO, ignore_errors=True)
REPO.mkdir(parents=True)
with tarfile.open(DATA_DIR / "snapshots" / f"{TASK}.tgz") as tf:
    tf.extractall(REPO, filter="data")
r = sh("git add -A && git -c user.name=dev -c user.email=dev@local commit -qm baseline --allow-empty "
       "&& git tag -f baseline")
assert r.returncode == 0, r.stderr

# %% Test env (one-time per task)
if not (VENV / "bin" / "python").exists():
    print("creating test env (first run only)...")
    if WHEELS:                                     # offline (Kaggle): only the competition wheels
        r = sh(f"{sys.executable} -m venv {VENV} && {VENV}/bin/pip install -q --no-index --find-links {WHEELS} "
               f"-e {REPO} pytest httpx 'anyio<4.15'", cwd=WORK)
    else:
        r = sh(f"uv venv -q --python 3.12 {VENV} && "
               f"uv pip install -q --python {VENV}/bin/python -e {REPO} pytest dirty-equals inline-snapshot httpx "
               f"python-multipart orjson typer "
               f"'anyio<4.15'", cwd=WORK)
    assert r.returncode == 0, r.stderr
print("repo:", REPO)
print("env: ", VENV)


# %% Tools (same names/args as harness tools)
def cut(s):
    return s if len(s) <= MAX_OUT else s[:MAX_OUT] + f"\n... [truncated {len(s) - MAX_OUT} chars]"


def ok(**kw):
    return json.dumps({"status": "ok", **kw})


def err(kind, msg):
    return json.dumps({"status": "error", "error_type": kind, "error_message": msg})


def resolve(filepath):
    p = filepath.removeprefix("/workspace/").lstrip("/")
    if ".." in Path(p).parts:
        raise ValueError("path must not contain '..'")
    return REPO / p


def run_command(command):
    env_path = f"{VENV}/bin:" + os.environ["PATH"]
    try:
        r = subprocess.run(["bash", "-c", command], cwd=REPO, capture_output=True, text=True,
                           timeout=CMD_TIMEOUT, env={**os.environ, "PATH": env_path,
                                                     "VIRTUAL_ENV": str(VENV)})
    except subprocess.TimeoutExpired:
        return err("TimeoutExceeded", f"command timed out after {CMD_TIMEOUT}s")
    out = dict(stdout=cut(r.stdout), stderr=cut(r.stderr), exit_code=r.returncode)
    return ok(**out) if r.returncode == 0 else json.dumps(
        {"status": "error", "error_type": "CommandError", "error_message": f"exit code {r.returncode}",
         "details": out})


def read_file(filepath, start_line=None, end_line=None):
    p = resolve(filepath)
    if not p.is_file():
        return err("FileNotFound", filepath)
    lines = p.read_text(errors="replace").splitlines()
    s, e = (start_line or 1), (end_line or len(lines))
    body = "\n".join(f"{i}: {lines[i - 1]}" for i in range(max(s, 1), min(e, len(lines)) + 1))
    return ok(filepath=filepath, total_lines=len(lines), content=cut(body))


def edit_file(filepath, old_string, new_string, allow_multiple=False):
    p = resolve(filepath)
    if not p.is_file() or not old_string:
        return err("FileEditError", "file missing or old_string empty")
    text = p.read_text()
    n = text.count(old_string)
    if n == 0:
        return err("FileEditError", "old_string not found (exact match required)")
    if n > 1 and not allow_multiple:
        return err("FileEditError", f"old_string matches {n} times; add more context")
    p.write_text(text.replace(old_string, new_string))
    return ok(filepath=filepath, replacements=n, diff=cut(sh(f"git diff -- '{p.relative_to(REPO)}'").stdout))


def write_file(filepath, content):
    p = resolve(filepath)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)
    return ok(filepath=filepath, size=len(content))


def submit_patch():
    sh("git add -N .")
    return ok(patch=cut(sh("git diff baseline").stdout))


TOOLS = {f.__name__: f for f in [run_command, read_file, edit_file, write_file, submit_patch]}


def schema(name, desc, props, required):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "properties": props, "required": required}}}


S, I, B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
TOOL_SCHEMAS = [
    schema("run_command", "Run a bash command in the repository root.", {"command": S}, ["command"]),
    schema("read_file", "Read a file with line numbers. Optional 1-based line range.",
           {"filepath": S, "start_line": I, "end_line": I}, ["filepath"]),
    schema("edit_file", "Replace old_string with new_string in a file. old_string must match exactly once.",
           {"filepath": S, "old_string": S, "new_string": S, "allow_multiple": B},
           ["filepath", "old_string", "new_string"]),
    schema("write_file", "Create or overwrite a file.", {"filepath": S, "content": S}, ["filepath", "content"]),
    schema("submit_patch", "Submit your changes. Call once when the fix is done and tested.", {}, []),
]

# %% Agent: new conversation + client (re-run to restart the agent)
messages = [
    {"role": "system", "content": SYSTEM},
    {"role": "user", "content": f"Fix this issue in the repository.\n\n<issue>\n{row.problem_statement}\n</issue>"},
]
if not GRADE_WITH_GOLD:
    client = OpenAI(base_url=URL, api_key=API_KEY, max_retries=RETRIES)
    MODEL = MODEL or client.models.list().data[0].id
    print("llm:", URL, "model:", MODEL)
    steps, idle, done = 0, 0, False

# %% Agent loop (re-run to continue after a stop; raise MAX_STEPS first)
if not GRADE_WITH_GOLD:
    idle = 0
    while steps < MAX_STEPS and idle < 3 and not done:
        resp = client.chat.completions.create(model=MODEL, messages=messages, tools=TOOL_SCHEMAS,
                                              max_tokens=MAX_TOKENS, **EXTRA)
        msg = resp.choices[0].message
        think = getattr(msg, "reasoning_content", None) or getattr(msg, "reasoning", None)
        if think:
            print(f"\n💭 {think[:600]}")
        if msg.content:
            print(f"\n🗣  {msg.content[:600]}")
        calls = msg.tool_calls or []
        messages.append({"role": "assistant", "content": msg.content or "",
                         **({"tool_calls": [c.model_dump() for c in calls]} if calls else {})})
        if not calls:
            idle += 1
            messages.append({"role": "user", "content": "Continue. Use a tool, or call submit_patch if done."})
            continue
        idle = 0
        for c in calls:
            steps += 1
            try:
                args = json.loads(c.function.arguments or "{}")
                result = TOOLS[c.function.name](**args)
            except Exception as e:                       # bad name/args → tell the model, keep going
                args, result = c.function.arguments, err(type(e).__name__, str(e))
            print(f"\n🔧 [{steps}] {c.function.name}({json.dumps(args)[:300]})\n   → {result[:400]}")
            messages.append({"role": "tool", "tool_call_id": c.id, "content": result})
            done = done or c.function.name == "submit_patch"
    print(f"\nstopped: submitted={done} steps={steps} idle_turns={idle}")
    (WORK / "trace.json").write_text(json.dumps(messages, indent=1))

# %% Agent patch
if GRADE_WITH_GOLD:
    (WORK / "gold.patch").write_text(row.patch.rstrip("\n") + "\n")
    print(sh("git apply ../gold.patch").stderr or "gold patch applied")
sh("git add -N .")
patch = sh("git diff baseline").stdout
(WORK / "patch.diff").write_text(patch)
print(patch or "(empty patch)")

# %% Grade (dev only: hidden tests, never sent to the model)
(WORK / "test.patch").write_text(row.test_patch.rstrip("\n") + "\n")  # git apply needs final newline
test_files = sorted({ln[6:] for ln in row.test_patch.splitlines() if ln.startswith("+++ b/")})
r = sh("git apply ../test.patch")
assert r.returncode == 0, r.stderr
r = sh(f"{VENV}/bin/python -m pytest -q -p no:cacheprovider " + " ".join(test_files))
print(r.stdout[-3000:], r.stderr[-1000:])
verdict = "✅ PASS" if r.returncode == 0 else "❌ FAIL"
print(verdict)
(WORK / "grade.txt").write_text(f"{verdict}\n\n{r.stdout}\n{r.stderr}")
sh("git checkout -- " + " ".join(test_files))

# %%
