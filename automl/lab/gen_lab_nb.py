"""Generate automl/lab/automl-lab.ipynb (run once; the notebook is the product)."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(sys.argv[1])
OUT = ROOT / "automl" / "lab" / "automl-lab.ipynb"
cells = []


def md(s):
    cells.append({"cell_type": "markdown", "metadata": {}, "source": s.strip("\n").splitlines(True)})


def code(s):
    cells.append({"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
                  "source": s.strip("\n").splitlines(True)})


prog = (ROOT / "automl/program.md").read_text()
fixed = re.search(r"<!-- FIXED_RULES:BEGIN[^\n]*-->\n(.*?)<!-- FIXED_RULES:END", prog, re.S).group(1).strip()
prompt0 = (ROOT / "automl/versions/v000/bundle/prompts/system.md").read_text()
assert "'''" not in prompt0
prompt0 = prompt0.replace(fixed, "{{FIXED_RULES}}")
assert "{{FIXED_RULES}}" in prompt0

md("""
# AutoML lab: edit, run, look, repeat

One notebook for one experiment loop on the Gemma 4 dev-agent bundle.

**How to use**
1. Edit cell **KNOBS** (next cell): parent version, tasks, prompt, sampling, tools.
2. Run **setup** and **preflight** once per kernel.
3. Run **build -> run -> results -> inspect -> compare -> history**. Change a knob, run again from **build**.
4. Happy with a change? Last cell prints the human promotion commands. It never promotes or submits.

**Rules this notebook enforces** (source: `automl/program.md`, `CLAUDE.md`)
- Runs go only through `automl/tools/run_tier.sh` (budget flags, key, amd64 image, staged `thinking_level`).
- Scratch bundle lives in `automl/versions/vlab/` (git-ignored). Real versions are never touched.
- Budgets are fixed: 28 tool calls, 8 minutes. Not a knob.
- FIXED RULES block is injected from `program.md` into the prompt every build. `{{FIXED_RULES}}` marks where.
- No task ids, repo file names, gold patch text in the prompt. `check_bundle.sh` checks this.
- Local 31B on Ollama Cloud is a signal, not the Kaggle model. One run is noisy (flip rate 4/24): use `REPEATS=3` before believing a gain.
""")

md("## 1. KNOBS (edit here)")
code('''
# ============================ KNOBS: edit, then run from "build" down ============================
LAB = "vlab"                    # scratch version name (must start with "vlab")
PARENT = "v000"                 # bundle to copy first (best so far = v000)

# --- which tasks ---
TASKS = ["requests_7315", "rich_3882", "rich_3894"]   # explicit ids; [] = use TIER below
TIER = "smoke"                  # smoke | dev1 | dev2 | dev | check | reserve   (used only if TASKS is empty)
REPEATS = 1                     # runs per knob set. 3 = real signal, 1 = quick look
LANGFUSE = False                # True = upload runs to Langfuse (needs keys in .env)
REUSE_RUN_DIRS = []             # e.g. ["results/automl/v003/dev1_1109_1706"]: skip running, only analyse these

# --- prompt (L1). Whole system.md. {{FIXED_RULES}} is replaced by the human-owned block. ---
# Set PROMPT = None to keep the parent's prompt unchanged.
PROMPT = r\'\'\'''' + prompt0 + '''\'\'\'

# extra files inside the bundle, path -> text (L1 extra prompts, L6 skills). Example:
#   EXTRA_FILES = {"prompts/extra.md": "text", "skills/foo/SKILL.md": "---\\nname: foo\\n..."}
EXTRA_FILES = {}

# --- sampling (L2). None = keep the parent's value. ---
SAMPLING = dict(
    temperature=0.2,            # 0.0 - 0.7
    top_p=0.95,                 # 0.8 - 1.0
    top_k=None,                 # >= 1
    presence_penalty=None,      # 0.0 - 1.0
    frequency_penalty=None,     # 0.0 - 1.0
    seed=None,
    max_output_tokens=16384,    # 4096 - 16384
    thinking_budget=4096,       # 0 - 8192 (locally only crosses bands: <=2048 LOW, <=8192 MEDIUM)
    include_thoughts=True,      # False only with thinking_budget 0
)

# --- limits (L3). budgets 28 calls / 8 min are fixed and NOT here ---
TIMEOUT_SECONDS = None          # 30 - 300, None = keep parent
MAX_TURNS = None                # 50 - 200, None = keep parent

# --- graph (L4/L5). Tools subset of the 6; keep run_command, read_file, edit_file. ---
TOOLS = ["run_command", "read_file", "edit_file", "write_file", "get_status", "submit_patch"]
AGENT_YAML_APPEND = ""          # raw YAML appended to agent.yaml, e.g. sub_agents / skills blocks

# --- inspect / compare ---
INSPECT_TASK = None             # e.g. "rich_3882". None = first failed task of the last run
INSPECT_RUN = -1                # which run of the last batch (-1 = last)
COMPARE_AGAINST = None          # None = auto-pick PARENT's run that overlaps most; or a results dir path
''')

md("## 2. Setup")
code('''
import os, sys, re, json, csv, time, shutil, subprocess, hashlib, difflib, signal, datetime
from pathlib import Path
import yaml
import pandas as pd
from IPython.display import clear_output, display, Markdown

ROOT = Path.cwd().resolve()
while not (ROOT / "automl" / "program.md").exists():
    if ROOT.parent == ROOT:
        raise SystemExit("open this notebook inside the gemma4-dev-agent repo")
    ROOT = ROOT.parent
os.chdir(ROOT)
PY = str(ROOT / ".venv/bin/python")
VERS = ROOT / "automl/versions"
RESULTS = ROOT / "results"
HISTORY = RESULTS / "lab" / "history.jsonl"
assert LAB.startswith("vlab"), "LAB must start with 'vlab' (guards against deleting a real version)"

# Key: run_tier.sh needs OLLAMA_API_KEY. If the kernel did not inherit it, read it from ~/.zshrc (never printed).
if not os.environ.get("OLLAMA_API_KEY"):
    zrc = Path.home() / ".zshrc"
    if zrc.exists():
        m = re.search(r"^\\s*export\\s+OLLAMA_API_KEY=[\\"']?([^\\"'\\s]+)", zrc.read_text(), re.M)
        if m:
            os.environ["OLLAMA_API_KEY"] = m.group(1)


def sh(cmd, **kw):
    return subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True, text=True, cwd=ROOT, **kw)


# Human-owned FIXED RULES block (verbatim between the markers in program.md)
_prog = (ROOT / "automl/program.md").read_text()
FIXED = re.search(r"<!-- FIXED_RULES:BEGIN[^\\n]*-->\\n(.*?)<!-- FIXED_RULES:END", _prog, re.S).group(1).strip()

# Tasks, split, difficulty. Only problem_statement is ever shown (never patch / test_patch).
TASK_ROWS = {}
for _l in open(ROOT / "data/tasks.jsonl"):
    _r = json.loads(_l)
    TASK_ROWS[_r["instance_id"]] = _r
SPLIT = json.load(open(ROOT / "automl/split.json"))["tiers"]
CLASSES = {r["task"]: r for r in csv.DictReader(open(ROOT / "automl/task_classes.csv"))}
print("repo root:", ROOT)
print("tasks:", len(TASK_ROWS), "| tiers:", {k: len(v) for k, v in SPLIT.items()})
''')

md("## 3. Preflight")
code('''
checks = {
    "docker running": sh("docker info").returncode == 0,
    "sandbox image swebench-sandbox:amd64": sh("docker image inspect swebench-sandbox:amd64").returncode == 0,
    "OLLAMA_API_KEY set": bool(os.environ.get("OLLAMA_API_KEY")),
    ".venv/bin/swegemma": (ROOT / ".venv/bin/swegemma").exists(),
    "data/snapshots": (ROOT / "data/snapshots").exists(),
    "parent bundle": (VERS / PARENT / "bundle").exists() or (PARENT == "v000" and (ROOT / "automl/base").exists()),
}
for k, v in checks.items():
    print(("OK      " if v else "MISSING ") + k)
if not all(checks.values()):
    print("\\nfix the MISSING items before running (build cell still works without docker/key).")
''')

md("## 4. Tasks (pick ids for `TASKS`)")
code('''
rows = []
for tier, ids in SPLIT.items():
    for i in ids:
        c = CLASSES.get(i, {})
        rows.append(dict(tier=tier, task=i, repo=c.get("repo", ""), difficulty=c.get("difficulty", ""),
                         pass_31b=c.get("31b_pass/runs", ""), group=c.get("group", "")))
task_table = pd.DataFrame(rows)
with pd.option_context("display.max_rows", 200, "display.width", 160):
    display(task_table.sort_values(["tier", "difficulty", "task"]).reset_index(drop=True))

IDS = list(TASKS) if TASKS else list(SPLIT[TIER] if TIER in SPLIT else [])
if not TASKS and TIER in ("dev1", "dev2"):
    keep = {"easy"} if TIER == "dev1" else {"easy", "medium"}
    IDS = [i for i in SPLIT["dev"] if CLASSES.get(i, {}).get("difficulty") in keep]
print("\\nselected", len(IDS), "task(s):", IDS)
for i in IDS[:6]:
    print("\\n--", i, "|", CLASSES.get(i, {}).get("difficulty"), "| 31b pass", CLASSES.get(i, {}).get("31b_pass/runs"))
    print(TASK_ROWS[i]["problem_statement"].strip()[:500])
''')

md("## 5. Build the scratch bundle `vlab`")
code('''
BANNED_KEYS = {"system_instruction", "http_options", "safety_settings", "response_schema", "tools", "thinking_level"}
REQUIRED_TOOLS = {"run_command", "read_file", "edit_file"}
ALL_TOOLS = {"run_command", "read_file", "edit_file", "write_file", "get_status", "submit_patch"}


def _rng(name, v, lo, hi):
    if v is not None and not (lo <= v <= hi):
        raise ValueError(f"{name}={v} outside {lo}..{hi} (program.md lever table)")


def _parent_bundle(p):
    d = VERS / p / "bundle"
    if d.exists():
        return d
    if p == "v000" and (ROOT / "automl/base").exists():
        return ROOT / "automl/base"
    raise FileNotFoundError(p)


S = SAMPLING
_rng("temperature", S.get("temperature"), 0.0, 0.7)
_rng("top_p", S.get("top_p"), 0.8, 1.0)
_rng("top_k", S.get("top_k"), 1, 10**6)
_rng("presence_penalty", S.get("presence_penalty"), 0.0, 1.0)
_rng("frequency_penalty", S.get("frequency_penalty"), 0.0, 1.0)
_rng("max_output_tokens", S.get("max_output_tokens"), 4096, 16384)
_rng("thinking_budget", S.get("thinking_budget"), 0, 8192)
_rng("timeout_seconds", TIMEOUT_SECONDS, 30, 300)
_rng("max_turns", MAX_TURNS, 50, 200)
if S.get("include_thoughts") is False and S.get("thinking_budget") not in (0, None):
    raise ValueError("include_thoughts false only with thinking_budget 0")
if not set(TOOLS) <= ALL_TOOLS or not REQUIRED_TOOLS <= set(TOOLS):
    raise ValueError(f"TOOLS must be a subset of {sorted(ALL_TOOLS)} and keep {sorted(REQUIRED_TOOLS)}")

SRC = _parent_bundle(PARENT)
LAB_DIR = VERS / LAB
B = LAB_DIR / "bundle"
if LAB_DIR.exists():
    shutil.rmtree(LAB_DIR)
shutil.copytree(SRC, B, ignore=shutil.ignore_patterns(".DS_Store"))

# prompt (L1)
if PROMPT is not None:
    if "{{FIXED_RULES}}" in PROMPT:
        sys_md = PROMPT.replace("{{FIXED_RULES}}", FIXED)
    elif FIXED in PROMPT:
        sys_md = PROMPT
    else:
        first, _, rest = PROMPT.partition("\\n")
        sys_md = first + "\\n\\n" + FIXED + "\\n" + rest
    if len(sys_md) > 8000:
        raise ValueError(f"system.md is {len(sys_md)} chars, limit 8000")
    (B / "prompts").mkdir(exist_ok=True)
    (B / "prompts/system.md").write_text(sys_md)

# sampling (L2)
sp = B / "configs/sampling.yaml"
cfg = yaml.safe_load(sp.read_text()) or {}
tc = cfg.setdefault("thinking_config", {})
for k, v in S.items():
    if v is None:
        continue
    if k in ("thinking_budget", "include_thoughts"):
        tc[k] = v
    else:
        cfg[k] = v
bad = BANNED_KEYS & set(cfg)
if bad:
    raise ValueError(f"banned keys in sampling: {bad}")
sp.write_text(yaml.safe_dump(cfg, sort_keys=False))

# limits (L3): edit the two lines in place, keep comments and the fixed budgets
ec = B / "eval_config.yaml"
t = ec.read_text()
if TIMEOUT_SECONDS is not None:
    t = re.sub(r"^(\\s*timeout_seconds:\\s*)\\d+", rf"\\g<1>{TIMEOUT_SECONDS}", t, flags=re.M)
if MAX_TURNS is not None:
    t = re.sub(r"^(\\s*max_turns:\\s*)\\d+", rf"\\g<1>{MAX_TURNS}", t, flags=re.M)
ec.write_text(t)

# graph (L4/L5): replace the tools list, optionally append YAML
ay = B / "agent.yaml"
t = ay.read_text()
tools_block = "tools:\\n" + "".join(f"  - {x}\\n" for x in TOOLS)
t, n = re.subn(r"^tools:\\n(?:[ \\t]+- .*\\n?)+", tools_block, t, flags=re.M)
if n != 1:
    raise ValueError("could not find a `tools:` list in agent.yaml")
if AGENT_YAML_APPEND.strip():
    t = t.rstrip("\\n") + "\\n" + AGENT_YAML_APPEND.strip("\\n") + "\\n"
ay.write_text(t)

# extra files
for rel, txt in EXTRA_FILES.items():
    p = Path(rel)
    if p.is_absolute() or ".." in p.parts:
        raise ValueError(f"bad EXTRA_FILES path {rel}")
    if p.suffix == ".py" and not (len(p.parts) >= 3 and p.parts[0] == "skills" and p.parts[2] == "scripts"):
        raise ValueError(f".py only under skills/<name>/scripts/: {rel}")
    (B / p).parent.mkdir(parents=True, exist_ok=True)
    (B / p).write_text(txt)

# what changed vs parent
changed = False
for f in sorted(x for x in B.rglob("*") if x.is_file()):
    rel = f.relative_to(B)
    old = (SRC / rel).read_text() if (SRC / rel).exists() else ""
    new = f.read_text()
    if old != new:
        changed = True
        print(f"--- changed: {rel}")
        print("".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), "parent", "lab", n=1)))
print("no change vs parent (this run = baseline repeat)" if not changed else "")

chk = sh(["automl/tools/check_bundle.sh", str(B)])
print(chk.stdout.strip() or chk.stderr.strip())
if chk.returncode != 0:
    raise SystemExit("check_bundle FAILED: fix the knobs above, nothing was run")
PROMPT_CHARS = len((B / "prompts/system.md").read_text())
print(f"\\nbuilt {B.relative_to(ROOT)} | prompt {PROMPT_CHARS} chars | parent {PARENT}")
''')

md("## 6. Run (via `run_tier.sh`)")
code('''
def _tier_label():
    return TIER if (not TASKS and TIER in ("smoke", "dev", "dev1", "dev2", "check", "reserve")) else "smoke"


def _progress(rundir, total):
    f = Path(rundir) / "task_results.jsonl" if rundir else None
    if not f or not f.exists():
        return 0, 0
    rs = [json.loads(l) for l in f.read_text().splitlines() if l.strip()]
    return len(rs), sum(1 for r in rs if r.get("resolved"))


def run_once():
    env = os.environ.copy()
    env["LANGFUSE_UPLOAD"] = "1" if LANGFUSE else "0"
    if TASKS:
        env["ONLY_IDS"] = " ".join(TASKS)
    out = RESULTS / "lab" / "last_run.out"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w") as fh:
        p = subprocess.Popen(["automl/tools/run_tier.sh", LAB, _tier_label()], cwd=ROOT, env=env, stdout=fh,
                             stderr=subprocess.STDOUT, start_new_session=True)
    t0, rundir = time.time(), None
    try:
        while p.poll() is None:
            time.sleep(5)
            if rundir is None:
                for line in out.read_text().splitlines():
                    if line.startswith("results/"):
                        rundir = line.strip()
                        break
            done, ok = _progress(rundir, len(IDS))
            clear_output(wait=True)
            print(f"[{LAB}] {rundir or 'starting...'}  elapsed {int(time.time()-t0)}s  done {done}/{len(IDS)}  passed {ok}")
            if rundir and (ROOT / rundir / "run.log").exists():
                tail = (ROOT / rundir / "run.log").read_text().splitlines()[-4:]
                print("\\n".join("  | " + x[:160] for x in tail))
    except KeyboardInterrupt:
        os.killpg(p.pid, signal.SIGTERM)
        print("interrupted: run_tier.sh stopped (a sandbox container may need `docker ps` cleanup)")
        raise
    clear_output(wait=True)
    txt = out.read_text()
    first = [l for l in txt.splitlines() if l.startswith("results/")]
    rundir = first[0].strip() if first else None
    done, ok = _progress(rundir, len(IDS))
    print(f"exit {p.returncode} | {rundir} | done {done}/{len(IDS)} | passed {ok} | {int(time.time()-t0)}s")
    if p.returncode != 0:
        print(txt[-2000:])
    return rundir


LAST_RUNS = []
if REUSE_RUN_DIRS:
    LAST_RUNS = list(REUSE_RUN_DIRS)
    print("reusing", LAST_RUNS)
else:
    if not all(checks.values()):
        raise SystemExit("preflight has MISSING items, fix them first")
    for _i in range(REPEATS):
        print(f"--- repeat {_i+1}/{REPEATS}")
        d = run_once()
        if d:
            LAST_RUNS.append(d)
''')

md("## 7. Results")
code('''
def load_run(d):
    f = ROOT / d / "task_results.jsonl"
    rs = [json.loads(l) for l in f.read_text().splitlines() if l.strip()] if f.exists() else []
    return pd.DataFrame([dict(task=r["instance_id"], resolved=bool(r.get("resolved")),
                              minutes=round((r.get("duration_seconds") or 0) / 60, 1),
                              tool_calls=r.get("tool_calls"), llm_calls=r.get("total_llm_calls"),
                              patch_bytes=r.get("agent_patch_size"), error=(r.get("error") or "")[:60])
                         for r in rs])


def parent_tally(parent):
    """task -> (passed, runs) over all runs recorded in the parent's meta.json."""
    mp = VERS / parent / "meta.json"
    tally = {}
    if not mp.exists():
        return tally
    for run in json.load(open(mp)).get("runs", []):
        df = load_run(run["results_dir"]) if run.get("results_dir") else pd.DataFrame()
        for _, r in df.iterrows():
            a, b = tally.get(r.task, (0, 0))
            tally[r.task] = (a + int(r.resolved), b + 1)
    return tally


frames = []
for n, d in enumerate(LAST_RUNS):
    df = load_run(d)
    df["run"] = n
    frames.append(df)
if not frames or all(f.empty for f in frames):
    print("no results yet (see the run cell output)")
else:
    allr = pd.concat(frames)
    PT = parent_tally(PARENT)
    summ = allr.groupby("task").agg(lab_pass=("resolved", "sum"), runs=("resolved", "size"),
                                    min_avg=("minutes", "mean"), calls_avg=("tool_calls", "mean")).reset_index()
    summ["lab"] = summ.lab_pass.astype(int).astype(str) + "/" + summ.runs.astype(str)
    summ["parent"] = summ.task.map(lambda t: f"{PT[t][0]}/{PT[t][1]}" if t in PT else "-")
    summ["difficulty"] = summ.task.map(lambda t: CLASSES.get(t, {}).get("difficulty", ""))
    display(summ[["task", "difficulty", "lab", "parent", "min_avg", "calls_avg"]].round(1))
    tot = int(allr.resolved.sum())
    print(f"lab passes {tot}/{len(allr)} over {len(LAST_RUNS)} run(s) | mean minutes {allr.minutes.mean():.1f} | "
          f"empty patches {(allr.patch_bytes.fillna(0) == 0).sum()} | errors {(allr.error != '').sum()}")
    if len(LAST_RUNS) == 1:
        print("note: 1 run is noisy (flip rate ~4/24). Set REPEATS=3 before believing a gain.")
    for d in LAST_RUNS:
        r = sh([PY, "-I", "automl/tools/score.py", "show", "--no-meta", "--tasks", d])
        print("\\n=== score.py show", d)
        print((r.stdout or r.stderr).strip())
''')

md("## 8. Inspect one task (patch, tool calls, test output)")
code('''
def inspect_task(task=None, run_idx=-1, max_steps=60):
    if not LAST_RUNS:
        return print("no runs")
    d = ROOT / LAST_RUNS[run_idx]
    df = load_run(LAST_RUNS[run_idx])
    if task is None:
        bad = df[~df.resolved]
        task = (bad.task.iloc[0] if len(bad) else df.task.iloc[0])
    print("RUN", d.relative_to(ROOT), "| TASK", task, "|", df[df.task == task].to_dict("records"))
    p = d / "patches" / f"{task}.patch"
    print("\\n--- agent patch ---\\n" + (p.read_text()[:3000] if p.exists() else "(none)"))
    tp = d / "test_outputs" / f"{task}.log"
    print("\\n--- test output (tail) ---\\n" + (tp.read_text()[-2500:] if tp.exists() else "(none)"))
    tr = d / "traces" / f"trace_{task}.json"
    if tr.exists():
        t = json.load(open(tr))
        print("\\n--- trace:", t.get("final_metrics"))
        n = 0
        for s in t["steps"]:
            for tc in s.get("tool_calls") or []:
                n += 1
                if n > max_steps:
                    break
                args = json.dumps(tc.get("arguments"), ensure_ascii=False)[:170]
                obs = str(s.get("observation"))[:120].replace("\\n", " ")
                print(f"{n:>3}. {tc.get('function_name')}({args})\\n       -> {obs}")
        msgs = [s for s in t["steps"] if s.get("source") == "agent" and s.get("message")]
        if msgs:
            print("\\n--- last agent message ---\\n" + str(msgs[-1]["message"])[:1200])
    lg = d / "logs" / f"{task}.log"
    if lg.exists():
        print("\\n--- log (tail) ---\\n" + lg.read_text()[-1200:])


inspect_task(INSPECT_TASK, INSPECT_RUN)
''')

md("## 9. Compare with the parent")
code('''
def parent_run_for(ids, parent):
    mp = VERS / parent / "meta.json"
    if not mp.exists():
        return None
    best, best_ov = None, 0
    for run in json.load(open(mp)).get("runs", []):
        d = run.get("results_dir")
        if not d or not (ROOT / d).exists():
            continue
        ov = len(set(load_run(d).task) & set(ids)) if not load_run(d).empty else 0
        if ov >= best_ov and ov > 0:
            best, best_ov = d, ov
    return best


ids_run = set(pd.concat([load_run(d) for d in LAST_RUNS]).task) if LAST_RUNS else set()
base = COMPARE_AGAINST or parent_run_for(ids_run, PARENT)
if not base or not LAST_RUNS:
    print("nothing to compare (no parent run found); set COMPARE_AGAINST to a results dir")
else:
    print("best (parent):", base, "\\ncand (lab):   ", LAST_RUNS)
    r = sh([PY, "-I", "automl/tools/score.py", "compare", "--best", base, "--cand", *LAST_RUNS])
    print((r.stdout or r.stderr).strip())
    print("\\nreminder: program.md gate = KEEP only if net gain >= MIN_GAIN (3 at stage 1, 4 later) on the stage tier.")
''')

md("## 10. History of lab runs (saved in `results/lab/history.jsonl`)")
code('''
def knob_summary():
    s = SAMPLING
    return dict(parent=PARENT, temp=s.get("temperature"), top_p=s.get("top_p"), think=s.get("thinking_budget"),
                max_out=s.get("max_output_tokens"), tools=len(TOOLS), prompt_chars=PROMPT_CHARS,
                prompt_md5=hashlib.md5((B / "prompts/system.md").read_bytes()).hexdigest()[:8],
                extra_files=len(EXTRA_FILES))


if LAST_RUNS and not REUSE_RUN_DIRS:
    allr = pd.concat([load_run(d) for d in LAST_RUNS])
    entry = dict(time=datetime.datetime.now().isoformat(timespec="seconds"), tasks=sorted(set(allr.task)),
                 runs=LAST_RUNS, passed=int(allr.resolved.sum()), n=len(allr),
                 mean_min=round(float(allr.minutes.mean()), 1), **knob_summary())
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    with open(HISTORY, "a") as fh:
        fh.write(json.dumps(entry) + "\\n")
if HISTORY.exists():
    hist = pd.DataFrame([json.loads(l) for l in HISTORY.read_text().splitlines() if l.strip()])
    hist["ntasks"] = hist.tasks.map(len)
    with pd.option_context("display.max_colwidth", 40, "display.width", 200):
        display(hist[["time", "parent", "ntasks", "passed", "n", "mean_min", "temp", "top_p", "think", "prompt_md5",
                      "prompt_chars", "tools"]].tail(30))
else:
    print("no history yet")
''')

md("## 11. Promote helper (prints only, human runs it)")
code('''
nums = [int(m.group(1)) for p in VERS.iterdir() if (m := re.fullmatch(r"v(\\d{3})", p.name))]
nxt = f"v{max(nums) + 1:03d}"
print(f"""Candidate version -> {nxt}   (one idea per version, program.md "Experimentation")

  cp -R automl/versions/{LAB}/bundle automl/versions/{nxt}/bundle      # mkdir -p automl/versions/{nxt} first
  automl/tools/check_bundle.sh automl/versions/{nxt}/bundle
  automl/tools/run_tier.sh {nxt} smoke
  automl/tools/run_tier.sh {nxt} dev1                                   # stage tier, then score.py compare vs best

Then write automl/versions/{nxt}/meta.json + a results.tsv row the way earlier versions did.
Promote to submission/ and Kaggle submit: human only, see program.md "Promotion". Not done here.""")
''')

nb = {"cells": cells,
      "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                   "language_info": {"name": "python"}},
      "nbformat": 4, "nbformat_minor": 5}
OUT.parent.mkdir(exist_ok=True)
OUT.write_text(json.dumps(nb, indent=1, ensure_ascii=False))
print("wrote", OUT, len(cells), "cells")
