"""Shared helpers for the GEPA prompt optimiser (automl/gepa/).

Everything here is local tooling: it never edits automl/tools/, split.json, data/, program.md, existing
versions or submission/. Rollouts go through the unchanged `automl/tools/run_tier.sh` using throwaway
version dirs `automl/versions/vlabgepa_*` (gitignored by the `vlab*` rule); results land in `results/`
(gitignored), our own logs in `build/gepa/<run>/` (gitignored).
"""
import csv
import hashlib
import importlib.util
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True  # never write __pycache__ into automl/tools when loading score.py

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "automl" / "tools"
V000_BUNDLE = ROOT / "automl" / "versions" / "v000" / "bundle"
PROGRAM = ROOT / "automl" / "program.md"
MAX_PROMPT_CHARS = 8000  # L1 limit for prompts/system.md (program.md, lever table)
RULES_BEGIN, RULES_END = "<!-- FIXED_RULES:BEGIN", "<!-- FIXED_RULES:END -->"


# ---------------------------------------------------------------- score.py (read-only reuse)
_SCORE = None


def score_mod():
    global _SCORE
    if _SCORE is None:
        spec = importlib.util.spec_from_file_location("automl_score", TOOLS / "score.py")
        _SCORE = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_SCORE)
    return _SCORE


# ---------------------------------------------------------------- fixed block + assembly
def fixed_block() -> str:
    """Text between the FIXED_RULES markers of program.md, verbatim (no markers)."""
    lines = PROGRAM.read_text(encoding="utf-8").splitlines()
    bi = next(i for i, ln in enumerate(lines) if RULES_BEGIN in ln)
    ei = next(i for i, ln in enumerate(lines) if RULES_END in ln)
    block = "\n".join(lines[bi + 1:ei]).strip("\n")
    assert block.strip(), "FIXED_RULES block empty"
    return block


def _collapse(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def strip_block(text: str) -> str:
    """Remove the FIXED RULES block (any copy of its lines) and marker comments from `text`."""
    rules = [ln.rstrip() for ln in fixed_block().splitlines() if ln.strip()]
    kept = []
    for ln in text.splitlines():
        if ln.rstrip() in rules or "FIXED_RULES" in ln:
            continue
        kept.append(ln)
    return _collapse("\n".join(kept))


def assemble(candidate: str) -> str:
    """Full prompts/system.md: the fixed block verbatim at the top, then the candidate text."""
    return fixed_block() + "\n\n" + candidate.strip() + "\n"


def load_seed(seed_file=None) -> str:
    p = Path(seed_file) if seed_file else V000_BUNDLE / "prompts" / "system.md"
    return strip_block(p.read_text(encoding="utf-8"))


def chash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]


# ---------------------------------------------------------------- task sets
def load_tasks():
    return [json.loads(ln) for ln in (ROOT / "data" / "tasks.jsonl").read_text().splitlines() if ln.strip()]


def env_blocked_ids():
    """Ids that cannot be measured: StaticEnv (tests import a module with no wheel) or primary env_blocked
    in automl/failures.tsv. Returns {id: reason}."""
    out = {}
    senv = score_mod().StaticEnv(ROOT)
    split = json.loads((ROOT / "automl" / "split.json").read_text())
    for tid in split["task_repo"]:
        if senv.blocked(tid):
            out[tid] = "static: tests need module without wheel (" + ",".join(senv.missing(tid)) + ")"
    tsv = ROOT / "automl" / "failures.tsv"
    if tsv.exists():
        with open(tsv, newline="") as f:
            for r in csv.DictReader(f, delimiter="\t"):
                if r.get("primary_tag") == "env_blocked":
                    out.setdefault(r["task"], "failures.tsv: env_blocked in " + r.get("version", "?"))
    return out


SEEN_FILE = ROOT / "build" / "gepa" / "env_blocked_seen.json"  # learned across runs: {task: {"blocked": n, "ok": n}}


def record_env(results: dict):
    """Count, per task, rollouts that ended env_blocked vs not (shared by all runs; gitignored)."""
    seen = json.loads(SEEN_FILE.read_text()) if SEEN_FILE.exists() else {}
    for tid, r in results.items():
        if r.get("no_result") or r.get("_rejected") or r.get("learned_blocked"):
            continue
        d = seen.setdefault(tid, {"blocked": 0, "ok": 0})
        d["blocked" if r.get("primary") == "env_blocked" else "ok"] += 1
    SEEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    SEEN_FILE.write_text(json.dumps(seen, indent=1, sort_keys=True))


def learned_blocked(min_blocked=2):
    """Tasks that ended env_blocked in >= min_blocked rollouts and never otherwise: sandbox fault, not measurable."""
    seen = json.loads(SEEN_FILE.read_text()) if SEEN_FILE.exists() else {}
    return {t for t, d in seen.items() if d["blocked"] >= min_blocked and d["ok"] == 0}


def make_split(seed=20261114, val_frac=0.47):
    """Deterministic train/val split of the `reserve` tier, stratified by repo, env_blocked excluded.

    Returns (train, val, info). Asserts that no smoke/dev/check id is used."""
    split = json.loads((ROOT / "automl" / "split.json").read_text())
    tiers = split["tiers"]
    banned = set(tiers["smoke"]) | set(tiers["dev"]) | set(tiers["check"])
    blocked = env_blocked_ids()
    blocked.update({t: "learned: env_blocked in >=2 earlier rollouts, never otherwise" for t in learned_blocked()})
    pool = [t for t in tiers["reserve"] if t not in blocked]
    rng = random.Random(seed)
    train, val = [], []
    for repo in sorted({split["task_repo"][t] for t in pool}):
        ids = sorted(t for t in pool if split["task_repo"][t] == repo)
        rng.shuffle(ids)
        n_val = int(round(len(ids) * val_frac))
        val += ids[:n_val]
        train += ids[n_val:]
    train, val = sorted(train), sorted(val)
    assert not (set(train) | set(val)) & banned, "dev/check/smoke id leaked into GEPA split"
    assert not set(train) & set(val)
    assert set(train) | set(val) <= set(tiers["reserve"])
    info = {"reserve": len(tiers["reserve"]), "excluded_env_blocked": sorted(set(tiers["reserve"]) & set(blocked)),
            "train": len(train), "val": len(val), "seed": seed,
            "repos_train": dict(Counter(split["task_repo"][t] for t in train)),
            "repos_val": dict(Counter(split["task_repo"][t] for t in val))}
    return train, val, info


def assert_not_eval_tiers(ids):
    split = json.loads((ROOT / "automl" / "split.json").read_text())["tiers"]
    banned = set(split["smoke"]) | set(split["dev"]) | set(split["check"])
    bad = set(ids) & banned
    assert not bad, f"GEPA must never touch dev/check/smoke ids: {sorted(bad)}"


# ---------------------------------------------------------------- genericity guard
# Distinct names: always forbidden (word match, case-insensitive).
DISTINCT_NAMES = {"fastapi", "httpx", "starlette", "textual", "textualize", "pydantic", "uvicorn", "httpbin",
                  "urllib3", "tiangolo", "kennethreitz"}
# Ambiguous English words that are also repo names: forbidden only in code-like or naming contexts.
AMBIGUOUS = [
    r"\b(?:import|from)\s+(?:rich|requests|encode)\b", r"`(?:rich|requests|encode)`",
    r"\b(?:rich|requests)\.[A-Za-z_]", r"\b(?:rich|requests)\s+(?:library|package|repo|repository|module|project)\b",
    r"\b(?:the|in|for)\s+(?:Rich|Requests)\s+(?:code|codebase)\b",
]
GENERIC_FILES = {"conftest.py", "setup.py", "__init__.py", "pyproject.toml", "readme.md", "pytest.ini", "setup.cfg",
                 "tox.ini", "requirements.txt", "agent.yaml", "system.md", "tests.py"}
ALLOWED_IDENTS = {"read_file", "edit_file", "write_file", "run_command", "get_status", "submit_patch",
                  "search_similar_code", "get_code_neighbors", "get_code_subgraph", "test_target", "test_feature"}
TASK_ID_RE = re.compile(r"\b[a-z][a-z0-9]+_\d{3,6}\b")
FILE_RE = re.compile(r"\b[\w\-]+\.(?:py|md|yaml|yml|toml|json|txt|cfg|ini|rst)\b")
IDENT_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
_REPO_NAMES = None


def _repo_names():
    """(file basenames, identifiers, task ids) harvested from data/tasks.jsonl. Content is never stored or
    printed beyond the offending token in a rejection reason."""
    global _REPO_NAMES
    if _REPO_NAMES is None:
        files, idents, ids = set(), set(), set()
        for t in load_tasks():
            ids.add(t["instance_id"])
            for key in ("patch", "test_patch"):
                txt = t.get(key) or ""
                for m in re.finditer(r"^(?:\+\+\+ b|--- a)/(\S+)", txt, re.M):
                    base = os.path.basename(m.group(1)).lower()
                    if base not in GENERIC_FILES:
                        files.add(base)
                for m in re.finditer(r"^[+\- ]\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)", txt, re.M):
                    n = m.group(1)
                    camel = len(re.findall(r"[A-Z][a-z0-9]+", n)) >= 2
                    if len(n) >= 7 and not (n.startswith("__") and n.endswith("__")) and ("_" in n or camel) \
                            and n not in ALLOWED_IDENTS:
                        idents.add(n)
        _REPO_NAMES = (files, idents, ids)
    return _REPO_NAMES


def name_hits(text: str) -> Counter:
    """Counter of forbidden repo/file/function/task names found in `text`."""
    files, idents, ids = _repo_names()
    hits = Counter()
    for w in re.findall(r"\b[A-Za-z][A-Za-z0-9]+\b", text):
        if w.lower() in DISTINCT_NAMES:
            hits[("repo", w.lower())] += 1
    for pat in AMBIGUOUS:
        for m in re.finditer(pat, text, re.I):
            hits[("repo", m.group(0).lower())] += 1
    for m in TASK_ID_RE.finditer(text):
        if m.group(0) in ids or m.group(0).split("_")[0] in {"fastapi", "rich", "requests", "httpx"}:
            hits[("task_id", m.group(0))] += 1
    for m in FILE_RE.finditer(text):
        if m.group(0).lower() in files:
            hits[("repo_file", m.group(0).lower())] += 1
    for w in IDENT_RE.findall(text):
        if w in idents and w not in ALLOWED_IDENTS:
            hits[("repo_ident", w)] += 1
    return hits


def genericity_violations(candidate: str, seed: str):
    """Names in `candidate` beyond what the seed already contains (the seed is grandfathered)."""
    base, now = name_hits(seed), name_hits(candidate)
    return sorted(f"{k[0]}:{k[1]}" for k, n in now.items() if n > base.get(k, 0))


# ---------------------------------------------------------------- bundle staging + validation
def stage_bundle(dst_root: Path, full_prompt: str) -> Path:
    """Copy the v000 bundle to dst_root/bundle with prompts/system.md replaced."""
    b = Path(dst_root) / "bundle"
    if b.exists():
        shutil.rmtree(b)
    shutil.copytree(V000_BUNDLE, b, ignore=shutil.ignore_patterns(".DS_Store"))
    (b / "prompts" / "system.md").write_text(full_prompt, encoding="utf-8")
    return b


def run_check_bundle(bundle: Path):
    p = subprocess.run([str(ROOT / ".venv" / "bin" / "python"), "-I", str(TOOLS / "check_bundle.py"), str(bundle)],
                       capture_output=True, text=True)
    fails = [ln for ln in p.stdout.splitlines() if ln.startswith("FAIL")]
    return p.returncode == 0, "; ".join(fails) or p.stderr.strip()[:300]


def validate_candidate(candidate: str, seed: str, scratch: Path):
    """-> (assembled prompt or None, reason or None). Rejected candidates score 0 without any rollout."""
    cand = strip_block(candidate)
    if not cand.strip():
        return None, "empty candidate"
    if re.search(r"fixed[ _]rules", cand, re.I):
        return None, "candidate mentions FIXED RULES (the block is inserted by the harness, do not copy or edit it)"
    full = assemble(cand)
    if len(full) > MAX_PROMPT_CHARS:
        return None, f"too long: {len(full)} chars > {MAX_PROMPT_CHARS} (candidate part may use {MAX_PROMPT_CHARS - len(fixed_block()) - 2})"
    viol = genericity_violations(cand, seed)
    if viol:
        return None, "not generic, contains: " + ", ".join(viol[:8])
    b = stage_bundle(Path(scratch) / chash(full), full)
    ok, why = run_check_bundle(b)
    if not ok:
        return None, "check_bundle failed: " + why
    return full, None


# ---------------------------------------------------------------- rollouts through run_tier.sh
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def run_tier(version: str, tier: str, only_ids=None, concurrency=1, stderr_path=None, timeout=None):
    """Run `automl/tools/run_tier.sh <version> <tier>` unchanged. Returns (results_dir or None, returncode)."""
    env = dict(os.environ, LANGFUSE_UPLOAD="0", CONCURRENCY=str(concurrency))
    if only_ids:
        env["ONLY_IDS"] = " ".join(only_ids)
    else:
        env.pop("ONLY_IDS", None)
    errf = open(stderr_path, "w") if stderr_path else subprocess.DEVNULL
    try:
        p = subprocess.run(["bash", str(TOOLS / "run_tier.sh"), version, tier], cwd=ROOT, env=env, text=True,
                           stdout=subprocess.PIPE, stderr=errf, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"")
        out = out.decode() if isinstance(out, bytes) else out
        first = out.splitlines()[0].strip() if out.strip() else ""
        return (ROOT / first if first else None), 124
    finally:
        if stderr_path:
            errf.close()
    first = p.stdout.splitlines()[0].strip() if p.stdout.strip() else ""
    return (ROOT / first if first else None), p.returncode


def collect(rdir, ids=None):
    """Per-task result dicts from a results dir, using score.py's own pass/fail + failure tagging."""
    S = score_mod()
    rdir = Path(rdir)
    out = {}
    if not (rdir / "task_results.jsonl").exists():
        return out
    res = S.score_run(rdir, ROOT)
    for t in res["tasks"]:
        tid = t["id"]
        if ids is not None and tid not in ids:
            continue
        trace = S.read_json(rdir / "traces" / f"trace_{tid}.json", {}) or {}
        calls = S.trace_calls(trace)
        cmds = [str(a.get("command") or "").strip().replace("\n", " ; ")[:110] for n, a, _e in calls
                if n == "run_command"]
        msgs = [s["message"] for s in (trace.get("steps") or []) if isinstance(s, dict) and s.get("source") == "agent"
                and isinstance(s.get("message"), str) and s["message"].strip()]
        tlog = ANSI.sub("", S.read_text(rdir / "test_outputs" / f"{tid}.log")).strip()
        out[tid] = {"task": tid, "resolved": t["resolved"], "tags": t["tags"], "primary": t["primary"],
                    "tool_calls": t["tool_calls"], "minutes": round(t["minutes"], 2), "patch_size": t["patch"],
                    "empty_patch": t["patch"] == 0, "tool_format_leak": t["tool_leaks"] > 0,
                    "tool_leaks": t["tool_leaks"], "first_edit_call": t["cbe"],
                    "commands": cmds[:10], "final_message": (msgs[-1][-300:] if msgs else ""),
                    "test_tail": tlog[-600:]}
    return out


def feedback_text(r) -> str:
    """One plain-language line per task for the reflection LM."""
    if r.get("_rejected"):
        return f"REJECTED before running (score 0): {r['_rejected']}. Fix the prompt text so it passes this check."
    if r.get("no_result"):
        return "NO RESULT: the run produced no result for this task (infrastructure problem, ignore)."
    if r["resolved"]:
        return f"PASSED in {r['tool_calls']} tool calls, {r['minutes']} min."
    tag = r["primary"] or "unknown"
    why = {"env_blocked": "sandbox problem, not the agent's fault (ignore this task)",
           "bad_edit": "the edit broke the code (syntax/import error or patch did not apply)",
           "too_much_iteration": "ran out of calls/time or looped without editing early enough",
           "wrong_tool_selection": "broke a rule (full test suite, outside /workspace, test file touched, pip install)",
           "tool_format_leak": "tool calls were written as plain text, so no real call was made",
           "understanding_failure": "empty patch or patch touches none of the right files",
           "wrong_fix": "patch touches the right files but the checks still fail"}.get(tag, "")
    extra = " Tool calls written as text happened." if r["tool_format_leak"] and tag != "tool_format_leak" else ""
    return (f"FAILED ({tag}: {why}). {r['tool_calls']} tool calls, {r['minutes']} min, "
            f"first edit at call {r['first_edit_call']}, patch size {r['patch_size']}.{extra}")


def side_info(r) -> dict:
    if r.get("no_result") or r.get("_rejected"):
        return {"Task": r["task"], "Result": "rejected" if r.get("_rejected") else "no_result", "Feedback": feedback_text(r)}
    si = {"Task": r["task"], "Result": "pass" if r["resolved"] else "fail", "Feedback": feedback_text(r),
          "Failure tags": ",".join(r["tags"]) or "-", "Tool calls used": r["tool_calls"], "Minutes": r["minutes"],
          "Empty patch": r["empty_patch"], "Tool call written as text": r["tool_format_leak"],
          "First edit at call": r["first_edit_call"], "Commands run (first 10)": r["commands"],
          "Agent final message": r["final_message"]}
    if not r["resolved"]:
        si["Test output (tail)"] = r["test_tail"]
    return si


def run_batch(full_prompt: str, task_ids, label: str, out_dir: Path, concurrency=4, tag="g", log=print):
    """Evaluate one assembled prompt on `task_ids` through run_tier.sh. Returns (results by id, info dict).

    Retries once the tasks with no result or 0 tool calls (backend hiccups, not prompt effects)."""
    assert_not_eval_tiers(task_ids)
    out_dir = Path(out_dir)
    (out_dir / "logs").mkdir(parents=True, exist_ok=True)
    results, rdirs, t0 = {}, [], time.time()
    todo = list(task_ids)
    for attempt in (1, 2):
        if not todo:
            break
        vname = f"vlabgepa_{tag}_{label}_{attempt}_{int(time.time()) % 100000}"
        vdir = ROOT / "automl" / "versions" / vname
        stage_bundle(vdir, full_prompt)
        try:
            timeout = int((len(todo) / max(1, concurrency) + 1) * 12 * 60 + 600)
            rdir, rc = run_tier(vname, "reserve", todo, concurrency, out_dir / "logs" / f"{label}_{attempt}.stderr",
                                timeout)
        finally:
            shutil.rmtree(vdir, ignore_errors=True)  # staged copy stays in <results dir>/bundle_local
        got = collect(rdir, set(todo)) if rdir else {}
        log(f"[gepa] {label} try {attempt}: rc={rc} results_dir={rdir.relative_to(ROOT) if rdir else None} "
            f"got={len(got)}/{len(todo)}")
        if rdir:
            rdirs.append(str(rdir.relative_to(ROOT)))
        for tid, r in got.items():
            r["attempt"] = attempt
            results[tid] = r
        todo = [t for t in todo if t not in got or (got[t]["tool_calls"] == 0 and got[t]["empty_patch"])]
        if attempt == 2:
            break
    record_env(results)
    for tid in task_ids:
        if tid not in results:
            results[tid] = {"task": tid, "resolved": False, "no_result": True, "tags": [], "primary": None,
                            "tool_calls": 0, "minutes": 0, "patch_size": 0, "empty_patch": True,
                            "tool_format_leak": False}
    wall = time.time() - t0
    n = len(task_ids)
    passed = sum(1 for t in task_ids if results[t]["resolved"])
    info = {"label": label, "n": n, "passed": passed, "mean": passed / n if n else 0.0,
            "wall_min": round(wall / 60, 2), "wall_min_per_rollout": round(wall / 60 / max(n, 1), 2),
            "mean_task_min": round(sum(results[t]["minutes"] for t in task_ids) / max(n, 1), 2),
            "no_result": [t for t in task_ids if results[t].get("no_result")], "results_dirs": rdirs}
    return results, info
