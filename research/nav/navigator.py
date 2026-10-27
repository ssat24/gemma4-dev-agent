"""Repository navigation agent (DSPy ReAct): read an issue, name the files and functions to change.

Tools mirror the competition harness (run_command, read_file, run_skill_script for repo-ast).
The instruction (seed_nav.md), the metric (nav_metric) and its feedback are separate so GEPA can optimize the instruction.

Usage:
  BACKEND=local .venv/bin/python research/nav/navigator.py --split val --limit 2
  BACKEND=cloud .venv/bin/python research/nav/navigator.py --split val --threads 4 --instruction FILE
Env: BACKEND = local | local-e2b | cloud (same as src/gemma_agent/loop_config.py). Results: results/nav/<timestamp>/results.jsonl
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import dspy

ROOT = Path(__file__).resolve().parents[2]
NAV = ROOT / "research" / "nav"
SEED = NAV / "seed_nav.md"
SKILL = ROOT / "submission" / "skills" / "repo-ast"
BUILD = Path(os.environ.get("NAV_WORK", "/tmp/nav"))   # outside the repo: Spotlight skips /tmp
CMD_TIMEOUT, MAX_OUT, MAX_FILE_LINES, MAX_FILE_CHARS = 60, 5000, 150, 10000
SECRET_PREFIXES = ("LANGFUSE_", "OLLAMA_", "KAGGLE_")
BACKENDS = {"cloud": ("https://ollama.com/v1", "gemma4:31b"),
            "local": ("http://localhost:11434/v1", "gemma4-e4b-32k"),
            "local-e2b": ("http://localhost:11434/v1", "gemma4-e2b-32k")}
HERE = threading.local()    # workspace of the task running in this thread


def load_dotenv(path):
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                os.environ.setdefault(*(x.strip().strip('"') for x in line.split("=", 1)))


# --- Workspace
def workspace(instance_id):
    """data/snapshots/<id>.tgz -> $NAV_WORK/<id>/repo (cached)."""
    work = BUILD / instance_id
    repo = work / "repo"
    if not repo.exists():
        tmp = work / "repo.tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        with tarfile.open(ROOT / "data" / "snapshots" / f"{instance_id}.tgz") as tf:
            tf.extractall(tmp, filter="data")
        tmp.rename(repo)
    return repo


# --- Tools (names, args and limits as in the harness)
def cut(s, limit=MAX_OUT):
    return s if len(s) <= limit else s[:limit] + f"\n... [truncated {len(s) - limit} chars]"


def ok(**kw):
    return json.dumps({"status": "ok", **kw})


def err(kind, msg, **details):
    return json.dumps({"status": "error", "error_type": kind, "error_message": msg, **details})


def clean_env():
    return {k: v for k, v in os.environ.items() if not k.startswith(SECRET_PREFIXES)}


def run_command(command: str) -> str:
    """Run a bash command in the repository root (60s timeout, output capped at 5000 chars)."""
    repo = HERE.repo
    try:
        r = subprocess.run(["bash", "-c", command.replace("/workspace", str(repo))], cwd=repo,
                           capture_output=True, text=True, timeout=CMD_TIMEOUT, env=clean_env())
    except subprocess.TimeoutExpired:
        return err("TimeoutExceeded", f"command timed out after {CMD_TIMEOUT}s")
    out = dict(stdout=cut(r.stdout), stderr=cut(r.stderr), exit_code=r.returncode)
    return ok(**out) if r.returncode == 0 else err("CommandError", f"exit code {r.returncode}", details=out)


def read_file(filepath: str, start_line: int | None = None, end_line: int | None = None) -> str:
    """Read a file with line numbers (max 150 lines, 10000 chars). Optional 1-based line range."""
    repo = HERE.repo
    rel = filepath.removeprefix("/workspace/")
    if rel.startswith("/") or ".." in Path(rel).parts:
        return err("PathError", f"Path traversal detected: '{filepath}' escapes workspace root.")
    p = repo / rel
    if not p.is_file():
        return err("FileNotFound", filepath)
    lines = p.read_text(errors="replace").splitlines()
    s = max(start_line or 1, 1)
    e = min(end_line or len(lines), len(lines), s + MAX_FILE_LINES - 1)
    body = "\n".join(f"{i}: {lines[i - 1]}" for i in range(s, e + 1))
    return ok(filepath=filepath, total_lines=len(lines), start_line=s, end_line=e, content=cut(body, MAX_FILE_CHARS))


def run_skill_script(skill_name: str, file_path: str, args: list[str] | None = None) -> str:
    """Run a script from a skill's scripts/ directory. Only the repo-ast skill exists."""
    if skill_name != "repo-ast":
        return err("SkillScriptError", f"unknown skill: {skill_name}")
    script = SKILL / ("" if file_path.startswith("scripts/") else "scripts") / file_path
    if not script.is_file():
        return err("SkillScriptError", f"script not found: {skill_name}/{file_path}")
    work = HERE.repo.parent
    env = clean_env()
    env.update(REPO_AST_ROOT=str(HERE.repo), REPO_AST_CACHE=str(work / "repo_ast_cache.json"))
    try:
        r = subprocess.run([sys.executable, "-I", str(script), *map(str, args or [])], cwd=work,
                           capture_output=True, text=True, timeout=CMD_TIMEOUT, env=env)
    except subprocess.TimeoutExpired:
        return err("TimeoutExceeded", f"script timed out after {CMD_TIMEOUT}s")
    out = dict(stdout=cut(r.stdout), stderr=cut(r.stderr))
    return ok(**out) if r.returncode == 0 else err("SkillScriptError", f"exit code {r.returncode}", details=out)


TOOLS = [run_command, read_file, run_skill_script]


# --- Program
class Navigate(dspy.Signature):
    pass


def make_signature(instruction):
    class Navigate(dspy.Signature):
        issue: str = dspy.InputField()
        files: list[str] = dspy.OutputField(desc="source files to change, most likely first, paths relative to the repo root")
        symbols: list[str] = dspy.OutputField(desc="qualified function/class names to change, e.g. Class.method or function")
    return Navigate.with_instructions(instruction)


def make_agent(instruction, adapter=None):
    return dspy.ReAct(make_signature(instruction), tools=TOOLS, max_iters=15)


def configure_lm(adapter="chat"):
    load_dotenv(ROOT / ".env")
    backend = "kaggle" if os.environ.get("LLM_URL") else os.environ.get("BACKEND", "cloud")   # LLM_URL(+LLM_MODEL): vLLM on Kaggle
    url, model = (os.environ["LLM_URL"], os.environ["LLM_MODEL"]) if backend == "kaggle" else BACKENDS[backend]
    key = "EMPTY" if backend == "kaggle" else "ollama" if backend.startswith("local") else os.environ["OLLAMA_API_KEY"]
    lm = dspy.LM(f"openai/{model}", api_base=url, api_key=key, max_tokens=8192, cache=False)
    dspy.configure(lm=lm, adapter=dspy.JSONAdapter() if adapter == "json" else dspy.ChatAdapter())
    return backend, model


def issue_text(row):
    hints = (row.get("hints_text") or "").strip()
    skill = (SKILL / "SKILL.md").read_text()
    return "\n\n".join([f"Problem Statement:\n{row['problem_statement']}",
                        *([f"## Hints:\n{hints}"] if hints else []),
                        f"## Available skill: repo-ast (use via run_skill_script)\n{skill}"])


# --- Metric
def norm(path):
    p = re.sub(r"^.*?/nav/[^/]+/repo/", "", str(path).strip())
    p = p.removeprefix("/workspace/")
    while p.startswith("./"):
        p = p[2:]
    return p.lstrip("/")


def parent(path):
    return str(Path(path).parent)


def file_credit(gold_path, preds, is_new):
    if gold_path in preds:
        return 1.0
    return 0.5 if is_new and any(parent(p) == parent(gold_path) for p in preds) else 0.0


def sym_match(gold, preds):
    last = gold.split(".")[-1]
    return any(p == gold or p.split(".")[-1] == last for p in preds)


def trajectory_calls(trajectory):
    """[(tool, args, observation)] from a dspy.ReAct trajectory dict."""
    traj = trajectory or {}
    return [(traj[k], traj.get(f"tool_args_{k.rsplit('_', 1)[1]}", {}), str(traj.get(f"observation_{k.rsplit('_', 1)[1]}", "")))
            for k in traj if k.startswith("tool_name_") and traj[k] != "finish"]


def tool_digest(trajectory):
    calls = trajectory_calls(trajectory)
    counts = {}
    for name, _, _ in calls:
        counts[name] = counts.get(name, 0) + 1
    keys = [(n, json.dumps(a, sort_keys=True, default=str)) for n, a, _ in calls]
    repeats = sorted({f"{n}({a[:80]})" for n, a in set(keys) if keys.count((n, a)) > 1})
    errors = [f"{n}: {o[:120]}" for n, _, o in calls if '"status": "error"' in o or o.startswith("Execution error")]
    ast_used = any(n == "run_skill_script" for n, _, _ in calls)
    return calls, counts, repeats, errors, ast_used


def explain(gold_files, preds, top1, recall, sym, calls, errors, repeats, ast_used, counts):
    msg = [f"Gold files: {gold_files}. Predicted files: {preds[:5]}."]
    if not preds:
        msg.append("The agent returned no files (it likely ran out of steps or failed to format the answer).")
    elif not top1:
        msg.append("The first predicted file is not a gold file: it ranked the wrong file first.")
    if recall < 1 and preds:
        msg.append("Some gold files are not in the first 3 predictions: look at callers/siblings, not only the first hit.")
    if sym < 1:
        msg.append("Some gold functions were not named: read the exact definition and name the enclosing function or class.")
    msg.append(f"Tool calls: {len(calls)} {counts or ''}. repo-ast used: {'yes' if ast_used else 'NO'}.")
    if errors:
        msg.append(f"Tool errors ({len(errors)}): {errors[:3]}")
    if repeats:
        msg.append(f"Repeated identical calls: {repeats[:3]} (wasted steps).")
    if len(calls) >= 14:
        msg.append("Used nearly all steps: it kept searching instead of deciding.")
    return " ".join(msg)


def nav_metric(gold, pred, trace=None, pred_name=None, pred_trace=None):
    gold_files = [norm(f) for f in gold.gold_files]
    new = {norm(f) for f in gold.get("new_files", [])}
    preds = [norm(f) for f in (getattr(pred, "files", None) or [])]
    syms = [str(s).strip() for s in (getattr(pred, "symbols", None) or [])]
    top1 = float(bool(preds) and preds[0] in gold_files)
    credits = [file_credit(g, preds[:3], g in new) for g in gold_files]
    recall = min(sum(credits) / min(len(gold_files), 3), 1.0) if gold_files else 0.0   # top-3 preds: 3 hits = full
    found_files = {g for g, c in zip(gold_files, credits) if c == 1.0}
    pairs = [(norm(f), s) for f, names in (gold.gold_symbols or {}).items() for s in names]   # {file: [names]}
    gold_syms = [s for _, s in pairs]
    hits = [f in found_files if s == "<module>" else sym_match(s, syms) for f, s in pairs]
    sym = sum(map(bool, hits)) / len(gold_syms) if gold_syms else 0.0
    score = 0.5 * top1 + 0.3 * recall + 0.2 * sym
    calls, counts, repeats, errors, ast_used = tool_digest(getattr(pred, "trajectory", None))
    fb = explain(gold_files, preds, top1, recall, sym, calls, errors, repeats, ast_used, counts)
    fb = (f"Gold symbols: {gold_syms}. Predicted symbols: {syms[:6]}. " + fb +
          " (Instruction must stay generic: it runs on unseen repos. Never name a file, class, function or"
          " library from these runs; describe the search habit instead.)")
    return dspy.Prediction(score=score, feedback=fb, top1=top1, file_recall=recall, sym_recall=sym,
                           calls=len(calls))


# --- Run
def example(row):
    return dspy.Example(**{k: row.get(k) for k in ("instance_id", "repo", "difficulty", "gold_files", "new_files",
                                                   "gold_symbols")}, issue=issue_text(row)).with_inputs("issue")


def load_split(split, limit=None):
    path = NAV / "data" / f"{split}.jsonl"
    rows = [json.loads(ln) for ln in path.read_text().splitlines() if ln.strip()]
    return rows[:limit] if limit else rows


def run_task(agent, row):
    ex = example(row)
    t0 = time.time()
    HERE.repo = workspace(row["instance_id"])
    out = dict(instance_id=row["instance_id"], difficulty=row.get("difficulty"), error=None)
    try:
        pred = agent(issue=ex.issue)
        m = nav_metric(ex, pred)
        out.update(files=list(pred.files), symbols=list(pred.symbols), trajectory=pred.trajectory,
                   score=m.score, top1=m.top1, file_recall=m.file_recall, sym_recall=m.sym_recall,
                   calls=m.calls, feedback=m.feedback)
    except Exception as e:
        out.update(error=f"{type(e).__name__}: {e}", score=0.0, top1=0.0, file_recall=0.0, sym_recall=0.0, calls=0,
                   files=[], symbols=[], trajectory={}, feedback=f"Agent crashed: {type(e).__name__}: {e}")
    out["seconds"] = round(time.time() - t0, 1)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="val")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--threads", type=int, default=1)
    ap.add_argument("--instruction", type=Path, default=SEED)
    ap.add_argument("--adapter", choices=["chat", "json"], default="chat")
    a = ap.parse_args()
    backend, model = configure_lm(a.adapter)
    agent = make_agent(a.instruction.read_text().strip())
    rows = load_split(a.split, a.limit)
    print(f"backend={backend} model={model} adapter={a.adapter} split={a.split} tasks={len(rows)}")
    with ThreadPoolExecutor(a.threads) as pool:
        results = list(pool.map(lambda r: run_task(agent, r), rows))
    out_dir = ROOT / "results" / "nav" / datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True)
    (out_dir / "results.jsonl").write_text("".join(json.dumps(r, default=str) + "\n" for r in results))
    print(f"{'id':28} {'diff':8} {'top1':>4} {'frec':>5} {'srec':>5} {'score':>5} {'calls':>5} {'sec':>6}")
    for r in results:
        print(f"{r['instance_id']:28} {str(r['difficulty']):8} {r['top1']:4.0f} {r['file_recall']:5.2f} "
              f"{r['sym_recall']:5.2f} {r['score']:5.2f} {r['calls']:5} {r['seconds']:6.1f}" + (f"  ERR {r['error'][:80]}" if r["error"] else ""))
    mean = lambda k: sum(r[k] for r in results) / max(len(results), 1)
    print(f"{'MEAN':37} {mean('top1'):4.2f} {mean('file_recall'):5.2f} {mean('sym_recall'):5.2f} {mean('score'):5.2f} {mean('calls'):5.1f} {mean('seconds'):6.1f}")
    print("saved", out_dir / "results.jsonl")


if __name__ == "__main__":
    main()
