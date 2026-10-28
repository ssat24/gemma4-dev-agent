# %% Setup: config + tracing live in src/gemma_agent/loop_config.py and loop_tracing.py
import inspect
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from openai import APIConnectionError, APITimeoutError, OpenAI

from gemma_agent import loop_config as cfg
from gemma_agent.loop_tracing import Run, cost_of, fetch_trace_cost, pytest_counts, token_summary, usage_of

REPO, VENV, WORK = cfg.REPO, cfg.VENV, cfg.WORK


def sh(cmd, cwd=REPO, timeout=600):
    return subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True, timeout=timeout)


# %% System prompt = the submission's agent.yaml instruction (edit the .md, re-run this cell + Agent cells)
# Generic rules only. No task hints.
SYSTEM = cfg.PROMPT_FILE.read_text()


def task_prompt(row):
    """First user message, same sections as the harness build_agent_prompt (§5.2). No graph tools here."""
    tree = sh('find . -maxdepth 3 -not -path "./.git/*" -not -name "*.pyc" -not -name "__pycache__" '
              '| sort | head -150').stdout.strip()
    hints = row.get("hints_text")
    hints = hints.strip() if isinstance(hints, str) else ""
    return "\n".join([
        f"You are evaluating a software engineering task for repository {row.repo}.\n\n"
        f"Problem Statement:\n{row.problem_statement}\n",
        *([f"## Hints:\n{hints}\n"] if hints else []),
        "## Task Budget (Session terminates when any budget is exhausted)\n"
        f"- Time allowance: {float(cfg.MAX_TIME_MIN)} minutes\n- Tool calls allowance: {cfg.MAX_TOOL_CALLS} calls\n"
        f"- Max loop iterations: {cfg.MAX_TURNS} turns\n",
        "## Execution Environment Rules\n"
        f"- Single command timeout: {cfg.CMD_TIMEOUT} seconds (commands exceeding this fail without ending the session)\n"
        f"- Command output limit: {cfg.MAX_OUT} characters\n"
        f"- File view limit: {cfg.MAX_FILE_LINES} lines per read_file call\n"
        f"- File character limit: {cfg.MAX_FILE_CHARS} characters per read_file call\n"
        "- Environment is offline (no network/PyPI access). All repository and test dependencies are ALREADY "
        "pre-installed. Do NOT attempt to run pip install or download packages.\n",
        "## Instructions:\n"
        "0. All source code is under `/workspace`. Do NOT search outside `/workspace` (e.g. `/usr/`, `/wheels/`, "
        "system site-packages). If imports fail, the issue is in the source code under `/workspace`, not in missing "
        "system packages.\n"
        "1. Analyze the problem statement and any provided hints carefully to identify all requested script paths, "
        "CLI subcommands, or Python modules.\n"
        "2. Inspect existing codebase conventions and test files before making edits.\n"
        "3. Verify your implementation using targeted tests or inline assertions before submitting.\n"
        "4. Call submit_patch only after your implementation is complete and verified.\n"
        "5. As your final action, you must return a text-only response reporting your completion to terminate "
        "the session.",
        "## Workspace Layout\nThe repository is located at `/workspace`. Here is the directory tree (up to 3 levels):\n"
        f"```\n{tree}\n```\n",
    ])


# %% Tools (same names, args and limits as the harness tools)
def cut(s, limit=cfg.MAX_OUT):
    return s if len(s) <= limit else s[:limit] + f"\n... [truncated {len(s) - limit} chars]"


def ok(**kw):
    return json.dumps({"status": "ok", **kw})


def err(kind, msg, **details):
    return json.dumps({"status": "error", "error_type": kind, "error_message": msg, **details})


def resolve(filepath):
    p = filepath.removeprefix("/workspace/")
    if p.startswith("/") or ".." in Path(p).parts:     # harness: file tools only inside /workspace (no /tmp)
        raise ValueError(f"Path traversal detected: '{filepath}' escapes workspace root.")
    return REPO / p


def run_command(command):
    env = {k: v for k, v in os.environ.items() if not k.startswith(cfg.SECRET_PREFIXES)}
    env.update(PATH=f"{VENV}/bin:" + env["PATH"], VIRTUAL_ENV=str(VENV))
    try:
        command = command.replace("/workspace", str(REPO))      # prompt says /workspace (harness repo path)
        r = subprocess.run(["bash", "-c", command], cwd=REPO, capture_output=True, text=True,
                           timeout=cfg.CMD_TIMEOUT, env=env)
    except subprocess.TimeoutExpired:
        return err("TimeoutExceeded", f"command timed out after {cfg.CMD_TIMEOUT}s")
    out = dict(stdout=cut(r.stdout), stderr=cut(r.stderr), exit_code=r.returncode)
    return ok(**out) if r.returncode == 0 else err("CommandError", f"exit code {r.returncode}", details=out)


def read_file(filepath, start_line=None, end_line=None):
    p = resolve(filepath)
    if not p.is_file():
        return err("FileNotFound", filepath)
    lines = p.read_text(errors="replace").splitlines()
    s = max(start_line or 1, 1)
    e = min(end_line or len(lines), len(lines), s + cfg.MAX_FILE_LINES - 1)   # max 150 lines per call
    body = "\n".join(f"{i}: {lines[i - 1]}" for i in range(s, e + 1))
    return ok(filepath=filepath, total_lines=len(lines), start_line=s, end_line=e,
              content=cut(body, cfg.MAX_FILE_CHARS))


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


def unescape_cloud_args(args):
    """Ollama Cloud only: ~30% of multi-line edit_file args arrive with literal '\\n' (backslash-n) instead of real
    newlines, so old_string never matches (Kaggle vLLM sends real newlines). Undo it only when the original old_string
    is not in the file and the unescaped one is, so real backslash-n in source code is never touched."""
    fix = lambda s: s.replace("\\n", "\n").replace("\\t", "\t").replace('\\"', '"') if isinstance(s, str) else s
    old = args.get("old_string")
    try:
        text = resolve(args.get("filepath", "")).read_text()
    except Exception:
        return args
    if isinstance(old, str) and old not in text and fix(old) != old and fix(old) in text:
        return {**args, "old_string": fix(old), "new_string": fix(args.get("new_string"))}
    return args


def write_file(filepath, content):
    p = resolve(filepath)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)
    return ok(filepath=filepath, size=len(content))


def run_skill_script(skill_name, file_path, args=None, short_options=None, positional_args=None):
    """ADK SkillToolset run_skill_script: skill scripts run next to the repo (harness: inside Container A)."""
    script = cfg.ROOT / "submission" / "skills" / skill_name / ("" if file_path.startswith("scripts/") else "scripts") / file_path
    if not script.is_file():
        return err("SkillScriptError", f"script not found: {skill_name}/{file_path}")
    argv = [str(v) for v in args] if isinstance(args, list) else \
        [x for k, v in (args or {}).items() for x in (f"--{k}", str(v))] + \
        [x for k, v in (short_options or {}).items() for x in (f"-{k}", str(v))] + \
        (["--", *map(str, positional_args)] if positional_args else [])
    env = {k: v for k, v in os.environ.items() if not k.startswith(cfg.SECRET_PREFIXES)}
    env.update(REPO_AST_ROOT=str(REPO), REPO_AST_CACHE=str(WORK / "repo_ast_cache.json"))
    try:
        r = subprocess.run([sys.executable, "-I", str(script), *argv], cwd=WORK, capture_output=True, text=True,
                           timeout=cfg.CMD_TIMEOUT, env=env)
    except subprocess.TimeoutExpired:
        return err("TimeoutExceeded", f"script timed out after {cfg.CMD_TIMEOUT}s")
    return ok(stdout=cut(r.stdout), stderr=cut(r.stderr)) if r.returncode == 0 else \
        err("SkillScriptError", f"exit code {r.returncode}", details=dict(stdout=cut(r.stdout), stderr=cut(r.stderr)))


def submit_patch():
    return ok(patch=cut(git_patch()))


TOOLS = {f.__name__: f for f in [run_command, read_file, edit_file, write_file, run_skill_script, submit_patch]}


def schema(name, desc, props, required):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "properties": props, "required": required}}}


S, I, B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
TOOL_SCHEMAS = [
    schema("run_command", "Run a bash command in the repository root.", {"command": S}, ["command"]),
    schema("read_file", f"Read a file with line numbers (max {cfg.MAX_FILE_LINES} lines). Optional 1-based range.",
           {"filepath": S, "start_line": I, "end_line": I}, ["filepath"]),
    schema("edit_file", "Replace old_string with new_string in a file. old_string must match exactly once.",
           {"filepath": S, "old_string": S, "new_string": S, "allow_multiple": B},
           ["filepath", "old_string", "new_string"]),
    schema("write_file", "Create or overwrite a file.", {"filepath": S, "content": S}, ["filepath", "content"]),
    schema("run_skill_script", "Run a script from a skill's scripts/ directory.",
           {"skill_name": S, "file_path": S,
            "args": {"anyOf": [{"type": "object"}, {"type": "array", "items": S}]},
            "short_options": {"type": "object"}, "positional_args": {"type": "array", "items": S}},
           ["skill_name", "file_path"]),
    schema("submit_patch", "Submit your changes. Call once when the fix is done and tested.", {}, []),
]
if os.environ.get("NO_SKILL_TOOL"):                 # bundle without skills: hide run_skill_script from the model
    TOOLS.pop("run_skill_script")
    TOOL_SCHEMAS = [t for t in TOOL_SCHEMAS if t["function"]["name"] != "run_skill_script"]


# Aider-style bundles (BUNDLE_DIR=<bundle> with agent_class SequentialAgent): earlier stages run as short read-only
# loops, each output goes into state[output_key]; the last stage is the main Agent, its instruction filled from state.
# agent_tool refs (tools: - agent_tool: {config_path}) become tools that run a nested loop and return its final text.
SUB_MAX_TURNS = int(os.environ.get("SUB_MAX_TURNS", 12))
STAGE_STEPS = 0                                       # tool calls spent in stages/sub-agents, added to the budget


def _include_loader(base):
    import yaml

    class L(yaml.SafeLoader):
        pass

    def inc(loader, node):
        p = (Path(base) / loader.construct_scalar(node)).resolve()
        return yaml.load(p.read_text(), Loader=_include_loader(p.parent)) if p.suffix in (".yaml", ".yml") else p.read_text()

    L.add_constructor("!include", inc)
    return L


def load_agent(path):
    import yaml
    path = Path(path)
    return yaml.load(path.read_text(), Loader=_include_loader(path.parent)), path.parent


def run_stage(instruction, request, tool_names, label):
    """Nested agent loop: own prompt, tool subset. Returns its final text."""
    global STAGE_STEPS
    client = OpenAI(base_url=cfg.URL, api_key=cfg.API_KEY, max_retries=cfg.RETRIES)
    model = cfg.MODEL or client.models.list().data[0].id
    schemas = [t for t in TOOL_SCHEMAS if t["function"]["name"] in tool_names]
    msgs = [{"role": "system", "content": instruction}, {"role": "user", "content": request}]
    nudges = 0
    for _ in range(SUB_MAX_TURNS):
        resp = client.chat.completions.create(model=model, messages=msgs, **({"tools": schemas} if schemas else {}),
                                              max_tokens=cfg.MAX_TOKENS, **cfg.SAMPLING, **cfg.EXTRA)
        m = resp.choices[0].message
        calls = [c.model_dump() for c in m.tool_calls or []]
        msgs.append({"role": "assistant", "content": m.content or "", **({"tool_calls": calls} if calls else {})})
        if not calls:
            if not (m.content or "").strip() and nudges < 2:     # empty final turn: ask for the answer (like the harness nudge)
                nudges += 1
                msgs.append({"role": "user", "content": "Stop using tools. Write your final answer now, in the required format."})
                continue
            print(f"\n   ↳ [{label}] {(m.content or '')[:400]}")
            return m.content or ""
        for c in m.tool_calls:
            STAGE_STEPS += 1
            try:
                a = json.loads(c.function.arguments or "{}")
                if cfg.BACKEND == "cloud":
                    a = unescape_cloud_args(a)
                res = TOOLS[c.function.name](**a)
            except Exception as e:
                res = err(type(e).__name__, str(e))
            print(f"   ↳ [{label}] {c.function.name}({c.function.arguments[:120]})")
            msgs.append({"role": "tool", "tool_call_id": c.id, "content": res})
    return "(ran out of turns) " + (msgs[-2].get("content") or "")


def add_agent_tool(config_path, base):
    raw, _ = load_agent(Path(base) / config_path)
    names = [t for t in raw.get("tools", []) if isinstance(t, str)]
    TOOLS[raw["name"]] = lambda request, _r=raw, _n=names: ok(result=run_stage(_r["instruction"], request, _n, _r["name"]))
    TOOL_SCHEMAS.append(schema(raw["name"], raw.get("description", ""), {"request": {
        "type": "string", "description": "Everything the sub-agent needs: issue text and prior results."}}, ["request"]))


BUNDLE_DIR = Path(os.environ["BUNDLE_DIR"]) if os.environ.get("BUNDLE_DIR") else None
STAGES, EDITOR = [], None
if BUNDLE_DIR:
    _root, _ = load_agent(BUNDLE_DIR / "agent.yaml")
    _refs = [load_agent(BUNDLE_DIR / r["config_path"])[0] | {"_dir": (BUNDLE_DIR / r["config_path"]).parent}
             for r in _root.get("sub_agents", [])]
    STAGES, EDITOR = _refs[:-1], _refs[-1]
    for _t in EDITOR.get("tools", []):                 # editor's agent_tools (e.g. verifier)
        if isinstance(_t, dict):
            add_agent_tool(_t["agent_tool"]["config_path"], EDITOR["_dir"])
    _names = {t for t in EDITOR.get("tools", []) if isinstance(t, str)} | {
        Path(t["agent_tool"]["config_path"]).stem for t in EDITOR.get("tools", []) if isinstance(t, dict)}
    TOOL_SCHEMAS = [t for t in TOOL_SCHEMAS if t["function"]["name"] in _names]


def fill(text, state):
    for k, v in state.items():
        text = text.replace("{" + k + "}", v)
    return text


def run_stages(first_user_message):
    """Run the pre-stages; return the editor's filled instruction (the dynamic prompt)."""
    state = {}
    for st in STAGES:
        out = run_stage(fill(st["instruction"], state), first_user_message, st.get("tools", []), st["name"])
        state[st.get("output_key", st["name"])] = out
    return fill(EDITOR["instruction"], state)


def source(f):
    try:
        return inspect.getsource(f)
    except (OSError, TypeError):    # no source file (e.g. exec'd code): fall back to the name
        return f.__name__


# Prompt = SYSTEM text. Tools = what the model sees (schemas) + what the tools do (code, limits)
VERSIONS = {"workflow": cfg.WORKFLOW_VERSION, "prompt": cfg.short_hash(SYSTEM),
            "tools": cfg.short_hash(TOOL_SCHEMAS, [source(f) for f in TOOLS.values()], cfg.MAX_OUT,
                                    cfg.CMD_TIMEOUT, cfg.MAX_FILE_LINES, cfg.MAX_FILE_CHARS)}
print("versions:", VERSIONS)


# %% Task + workspace
def load_task(task):
    return pd.read_json(cfg.DATA_DIR / "tasks.jsonl", lines=True).set_index("instance_id").loc[task]


def reset_repo(task):
    """Fresh repo copy from the snapshot, committed and tagged `baseline` (patch = diff against it)."""
    shutil.rmtree(REPO, ignore_errors=True)
    REPO.mkdir(parents=True)
    with tarfile.open(cfg.DATA_DIR / "snapshots" / f"{task}.tgz") as tf:
        tf.extractall(REPO, filter="data")
    r = sh("git add -A && git -c user.name=dev -c user.email=dev@local commit -qm baseline --allow-empty "
           "&& git tag -f baseline")
    assert r.returncode == 0, r.stderr


def ensure_test_env():
    """Venv with the repo + test deps. Built once per task, reused after."""
    if (VENV / "bin" / "python").exists():
        return
    print("creating test env (first run only)...")
    if cfg.WHEELS:                                 # offline (Kaggle): only the competition wheels
        return offline_test_env()
    else:
        cmd = (f"uv venv -q --python 3.12 {VENV} && uv pip install -q --python {VENV}/bin/python -e {REPO} "
               f"'pytest<9.2' dirty-equals inline-snapshot httpx python-multipart orjson typer 'anyio<4.15' "
               f"'pygments==2.20.0' 'pytest-timeout==2.1.0' 'starlette<1'")   # rich: 2.21 changes colors (harness wheels have 2.20)
        # pytest-timeout: harness Dockerfile.sandbox has it (repos set `timeout =`; filterwarnings=error turns the unknown
        # option into an error). starlette>=1 warns "use httpx2" on TestClient import = error under filterwarnings=error
        if (REPO / "requirements-dev.txt").exists():  # e.g. requests: pytest-httpbin, trustme
            cmd += f" && cd {REPO} && uv pip install -q --python {VENV}/bin/python -r requirements-dev.txt"  # `-e .` = repo
    r = sh(cmd, cwd=WORK)
    assert r.returncode == 0, r.stderr


def offline_test_env():
    """Kaggle (no internet, python has no ensurepip): venv without pip, filled from the competition wheels like
    the harness sandbox/setup.py: repo deps that exist as wheels (transitive deps missing from the wheelhouse, e.g.
    typing-inspection, are copied from the kernel's own site-packages), then setup.py --fast-path (workspace .pth +
    harness pytest.ini/conftest.py, committed into the baseline like the harness does)."""
    import importlib.metadata
    import re
    import shlex
    import tomllib
    pip = (f"{sys.executable} -m pip --python {VENV}/bin/python install -q --no-index "
           + " ".join(f"--find-links {w}" for w in cfg.WHEELS.split(":")))
    reqs, name = [], ""
    if (REPO / "pyproject.toml").exists():
        pyproj = tomllib.loads((REPO / "pyproject.toml").read_text())
        proj, poetry = pyproj.get("project", {}), pyproj.get("tool", {}).get("poetry", {})
        name = re.sub(r"[-_.]+", "-", proj.get("name") or poetry.get("name", "")).lower()
        reqs += proj.get("dependencies", []) + [d for g in proj.get("optional-dependencies", {}).values() for d in g]
        reqs += [d for g in pyproj.get("dependency-groups", {}).values() for d in g if isinstance(d, str)]  # PEP 735
        poetry_deps = [poetry.get("dependencies", {}), *(g.get("dependencies", {}) for g in poetry.get("group", {}).values())]
        reqs += [k for deps in poetry_deps for k in deps if k.lower() != "python"]                           # names only
    for f in REPO.glob("**/requirements*.txt"):
        if ".git" not in f.parts:
            reqs += [ln.strip() for ln in f.read_text(errors="replace").splitlines()
                     if ln.strip() and not ln.strip().startswith(("#", "-"))]
    reqs += ["pytest<9.2", "httpx", "anyio<4.15", "wrapt", "pytest-timeout==2.1.0", "starlette<1", "pygments==2.20.0", "py", "attrs"]   # timeout/starlette: see local branch
    norm = lambda x: re.sub(r"[-_.]+", "-", x).lower()
    have = {norm(f.name.split("-")[0]) for w in cfg.WHEELS.split(":") for f in Path(w).glob("*.whl")}
    reqs = [re.sub(r"\[.*?\]", "", r) for r in reqs]                 # extras pull packages with no wheel
    reqs = sorted({r for r in reqs if norm(re.split(r"[\s\[<>=!~;]", r)[0]) in have - {name}})   # only what has a wheel
    q = lambda xs: " ".join(shlex.quote(x) for x in xs)
    r = sh(f"{sys.executable} -m venv --without-pip {VENV}", cwd=WORK)
    assert r.returncode == 0, r.stderr
    if sh(f"{pip} {q(reqs)}", cwd=WORK).returncode != 0:      # a requirement has no wheel: install what resolves
        for req in reqs:
            if sh(f"{pip} {q([req])}", cwd=WORK).returncode != 0:
                sh(f"{pip} --no-deps {q([req])}", cwd=WORK)
    site = next((VENV / "lib").glob("python*/site-packages"))
    for _ in range(3):                                         # copy still-missing deps from the kernel's python
        chk = sh(f"{sys.executable} -m pip --python {VENV}/bin/python check", cwd=WORK).stdout
        missing = set(re.findall(r"requires ([A-Za-z0-9_.-]+)[^,\n]*, which is not installed", chk))
        if not missing:
            break
        for m in missing:
            try:
                d = importlib.metadata.distribution(m)
            except importlib.metadata.PackageNotFoundError:
                continue
            for f in d.files or []:
                src = Path(d.locate_file(f))
                if src.is_file() and "__pycache__" not in f.parts:
                    (site / f).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy(src, site / f)
    setup = cfg.DATA_DIR / "sandbox" / "setup.py"
    if setup.exists():
        r = sh(f"{VENV}/bin/python {setup} --fast-path --workspace {REPO}", cwd=WORK)
        print(r.stdout[-300:], r.stderr[-300:])
        sh("git add -A && git -c user.name=dev -c user.email=dev@local commit -qm harness-config --allow-empty "
           "&& git tag -f baseline")


def git_patch():
    sh("git add -N .")                             # include new files in the diff
    return sh("git diff baseline").stdout


def grade(row):
    """Dev only: apply hidden tests, run them, revert them. Never shown to the model."""
    (WORK / "test.patch").write_text(row.test_patch.rstrip("\n") + "\n")  # git apply needs final newline
    test_files = sorted({ln[6:] for ln in row.test_patch.splitlines() if ln.startswith("+++ b/")})
    r = sh("git apply ../test.patch")
    assert r.returncode == 0, r.stderr
    r = sh(f"{VENV}/bin/python -m pytest -q -p no:cacheprovider " + " ".join(test_files))
    sh("git apply -R ../test.patch")                # also removes test files the patch added
    passed = r.returncode == 0
    (WORK / "grade.txt").write_text(f"{'✅ PASS' if passed else '❌ FAIL'}\n\n{r.stdout}\n{r.stderr}")
    return passed, r.stdout + r.stderr, test_files


def regression(patch):
    """Dev only: tests that passed before the agent's edit must still pass (the harness also checks PASS_TO_PASS).
    Runs the repo's tests/ dir with the patch; if anything fails, re-runs those ids on the baseline.
    Returns the ids that fail ONLY with the patch (a too-broad change). Hidden tests are not applied here."""
    if not patch or not (REPO / "tests").is_dir():
        return []
    cmd = f"timeout 900 {VENV}/bin/python -m pytest -q -p no:cacheprovider --tb=no -rfE -W ignore::DeprecationWarning "
    def failed(out):
        return sorted({ln.split(" - ")[0].split(" ", 1)[1] for ln in out.splitlines() if ln.startswith(("FAILED ", "ERROR "))})
    after = failed(sh(cmd + "tests", timeout=1000).stdout)
    if not after:
        return []
    sh("git stash push -u -q")                       # back to baseline
    try:
        before = set(failed(sh(cmd + " ".join(f"'{i}'" for i in after), timeout=1000).stdout))
    finally:
        sh("git stash pop -q")
    return [i for i in after if i not in before]


# %% Agent
@dataclass
class Agent:
    client: OpenAI
    model: str
    run: Run
    messages: list
    steps: int = 0
    turns: int = 0
    nudges: int = 0
    done: bool = False
    started: float = 0.0

    def call_llm(self):
        """One model turn = one Langfuse generation (input messages, thinking, tool calls, tokens, cost)."""
        self.turns += 1
        gen = self.run.child(name="choose-next-action", as_type="generation", model=self.model,
                             input=self.messages[:], model_parameters={"max_tokens": cfg.MAX_TOKENS, **cfg.SAMPLING, **cfg.EXTRA},
                             metadata={"turn": self.turns, "steps_so_far": self.steps, "tools": list(TOOLS)})
        t0 = time.time()
        try:
            for wait in (30, 60, 120, 0):                   # outages outlast the SDK's short retries
                try:
                    resp = self.client.chat.completions.create(model=self.model, messages=self.messages,
                                                               tools=TOOL_SCHEMAS, max_tokens=cfg.MAX_TOKENS, **cfg.SAMPLING, **cfg.EXTRA)
                    break
                except (APIConnectionError, APITimeoutError) as e:
                    if not wait:
                        raise
                    print(f"⚠️ {type(e).__name__}, retry in {wait}s")
                    time.sleep(wait)
        except Exception as e:
            gen.update(level="ERROR", status_message=f"{type(e).__name__}: {e}").end()
            self.run.log("llm_error", turn=self.turns, error=f"{type(e).__name__}: {e}")
            raise
        msg, finish = resp.choices[0].message, resp.choices[0].finish_reason
        think = getattr(msg, "reasoning_content", None) or getattr(msg, "reasoning", None)
        tool_calls = [c.model_dump() for c in msg.tool_calls or []]
        usage = usage_of(resp)
        near_full = usage.get("input", 0) > 0.9 * cfg.CONTEXT_LIMIT
        gen.update(output={"role": "assistant", "content": msg.content or "", "reasoning": think,
                           "tool_calls": tool_calls},
                   usage_details=usage, cost_details=cost_of(usage), metadata={"finish_reason": finish},
                   level="WARNING" if finish == "length" or near_full else None).end()
        self.run.log("llm_turn", turn=self.turns, seconds=round(time.time() - t0, 2), finish_reason=finish,
                     usage=usage, reasoning=think, content=msg.content, tool_calls=tool_calls)
        if think:
            print(f"\n💭 {think[:600]}")
        if msg.content:
            print(f"\n🗣  {msg.content[:600]}")
        self.messages.append({"role": "assistant", "content": msg.content or "",
                              **({"tool_calls": tool_calls} if tool_calls else {})})
        return msg.tool_calls or [], finish

    def nudge(self, finish):
        """Turn without a tool call: send the harness continuation message for how the turn ended."""
        self.nudges += 1
        text = cfg.NUDGE_LENGTH if finish == "length" else cfg.NUDGE_STOP
        self.run.child(name="nudge-no-tool-call", as_type="event", input=text,
                       metadata={"turn": self.turns, "nudges": self.nudges, "finish_reason": finish}).end()
        self.run.log("nudge", turn=self.turns, nudges=self.nudges, content=text)
        self.messages.append({"role": "user", "content": text})

    def call_tool(self, c):
        """One tool call = one Langfuse tool observation. Bad name/args → error result, the model keeps going."""
        self.steps += 1
        tool = self.run.child(name=c.function.name, as_type="tool",
                              metadata={"step": self.steps, "turn": self.turns, "tool_call_id": c.id})
        t0 = time.time()
        try:
            args = json.loads(c.function.arguments or "{}")
            if cfg.BACKEND == "cloud":
                args = unescape_cloud_args(args)
            result = TOOLS[c.function.name](**args)
        except Exception as e:
            args, result = c.function.arguments, err(type(e).__name__, str(e))
        res = json.loads(result)
        failed = res.get("status") == "error"
        tool.update(input=args, output=res, level="ERROR" if failed else None,
                    status_message=res.get("error_message") if failed else None).end()
        self.run.log("tool", step=self.steps, turn=self.turns, name=c.function.name, args=args, result=res,
                     seconds=round(time.time() - t0, 2))
        print(f"\n🔧 [{self.steps}] {c.function.name}({json.dumps(args)[:300]})\n   → {result[:400]}")
        self.messages.append({"role": "tool", "tool_call_id": c.id, "content": result})
        self.done = self.done or c.function.name == "submit_patch"

    def out_of_budget(self):
        """First harness budget that is used up, or None."""
        minutes = (time.time() - self.started) / 60
        return ("max_tool_calls" if self.steps >= cfg.MAX_TOOL_CALLS else
                "max_turns" if self.turns >= cfg.MAX_TURNS else
                "max_time" if minutes >= cfg.MAX_TIME_MIN else
                "max_nudges" if self.nudges >= cfg.MAX_NUDGES else None)

    def loop(self):
        """Run until submit_patch or a budget runs out. Re-call to continue (budgets keep counting)."""
        self.started = self.started or time.time()
        self.nudges = 0
        with self.run.context():
            while not self.done and not self.out_of_budget():
                calls, finish = self.call_llm()
                if not calls:
                    self.nudge(finish)
                    continue
                self.nudges = 0
                for c in calls:
                    self.call_tool(c)
        stop = dict(submitted=self.done, steps=self.steps, turns=self.turns, nudges=self.nudges,
                    minutes=round((time.time() - self.started) / 60, 1),
                    reason="submitted" if self.done else self.out_of_budget())
        self.run.log("stop", **stop)
        self.run.root.update(metadata={"stop": stop})
        (WORK / "trace.json").write_text(json.dumps(self.messages, indent=1))
        self.run.save()
        print(f"\nstopped: {stop}")
        return stop


def start_agent(row):
    """New conversation + Langfuse trace. Logs everything the model starts with: config, prompt, tools, issue."""
    client = OpenAI(base_url=cfg.URL, api_key=cfg.API_KEY, max_retries=cfg.RETRIES)
    model = cfg.MODEL or client.models.list().data[0].id
    global SYSTEM
    user_msg = task_prompt(row)
    if EDITOR:                                          # aider-style: map -> plan -> editor prompt built from them
        SYSTEM = run_stages(user_msg)
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": user_msg},
    ]
    config = dict(task=cfg.TASK, difficulty=cfg.DIFFICULTY, backend=cfg.BACKEND, repo=row.repo, base_commit=row.base_commit, llm_url=cfg.URL, model=model,
                  max_tool_calls=cfg.MAX_TOOL_CALLS, max_turns=cfg.MAX_TURNS, max_time_min=cfg.MAX_TIME_MIN,
                  max_tokens=cfg.MAX_TOKENS, cmd_timeout=cfg.CMD_TIMEOUT, max_out=cfg.MAX_OUT, extra=cfg.EXTRA,
                  sampling=cfg.SAMPLING,
                  versions=VERSIONS)
    run = Run(cfg.TASK, VERSIONS).start(row.problem_statement, metadata={   # tools keyed by name: SDK drops lists
        **config, "system_prompt": SYSTEM, "tools": {t["function"]["name"]: t["function"] for t in TOOL_SCHEMAS}})
    run.log("config", **config)
    run.log("system_prompt", content=SYSTEM)
    run.log("tools", schemas=TOOL_SCHEMAS)
    run.log("user", content=messages[1]["content"])
    print("llm:", cfg.URL, "model:", model, "\ntrace:", run.url)
    return Agent(client, model, run, messages, steps=STAGE_STEPS)


# %% Load task + fresh workspace (re-run before a new agent run)
row = load_task(cfg.TASK)
print(cfg.TASK, row.repo, row.base_commit, "\n", row.problem_statement[:500])
reset_repo(cfg.TASK)
ensure_test_env()

# %% Agent: new conversation + trace (re-run to restart the agent)
agent = None if cfg.GRADE_WITH_GOLD else start_agent(row)

# %% Agent loop (re-run to continue after a stop)
if agent:
    agent.loop()

# %% Patch
if cfg.GRADE_WITH_GOLD:
    (WORK / "gold.patch").write_text(row.patch.rstrip("\n") + "\n")
    print(sh("git apply ../gold.patch").stderr or "gold patch applied")
patch = git_patch()
(WORK / "patch.diff").write_text(patch)
print(patch or "(empty patch)")

# %% Grade, close the trace, cost
passed, test_out, test_files = grade(row)
print(test_out[-3000:], "\n✅ PASS" if passed else "\n❌ FAIL")
broke = regression(patch)
print("REGRESSION:", f"{len(broke)} new failures: {broke[:5]}" if broke else "none")
if agent:
    run = agent.run
    run.log("patch", chars=len(patch), diff=patch)
    run.log("grade", passed=passed, test_files=test_files, pytest_tail=test_out[-3000:])
    tokens = token_summary(run.events)
    tests = pytest_counts(test_out)
    run.log("tokens", **tokens)
    run.finish(patch or "(empty patch)", comment=test_out[-500:], scores={
        "hidden-tests-pass": passed,                          # BOOLEAN: all hidden tests green
        "no-regression": not broke,                           # BOOLEAN: no existing test broken by the patch
        "tests-passed": tests["passed"],                      # NUMERIC: counts from the pytest summary
        "tests-failed": tests["failed"] + tests["errors"],    # errors = collection/import failures
        "steps-taken": agent.steps,                           # tool calls
        "llm-turns": agent.turns,
        "minutes": round((time.time() - agent.started) / 60, 1),
        "peak-context-ratio": tokens["peak_vs_context"],      # > 1.0 = would overflow 32k on Kaggle
    })
    print("tokens:", tokens, "\ntests:", tests)
    print("langfuse:", fetch_trace_cost(run.root.trace_id, agent.turns), "\ntrace:", run.url)

# %% Run log: one row per event (full data in WORK/run_log.json)
if agent:
    print(pd.DataFrame([{k: e.get(k) for k in ("kind", "turn", "step", "name", "seconds", "usage")}
                        for e in agent.run.events]).to_string())

# %%
