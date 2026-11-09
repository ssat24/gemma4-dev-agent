#!/usr/bin/env python3
"""Score a `swegemma eval` result dir, tag failures, keep meta.json + scoreboard CSVs.

Subcommands: show, compare, csv, failures. Spec: automl/program.md (Failure tags, Output format,
Logging results). Stdlib only. Never writes into a results dir. Gold patch text is never
kept: only the set of file paths is read from data/tasks.jsonl.
"""
import argparse
import csv
import json
import math
import os
import re
import shlex
import sys
from pathlib import Path

PRIMARY_TAGS = ["env_blocked", "bad_edit", "too_much_iteration", "wrong_tool_selection", "tool_format_leak",
                "understanding_failure", "wrong_fix"]  # precedence order; the first match is the primary tag
# tool_format_leak is primary only for an empty patch with budget left (see tag_task); in any other failed
# task it is a secondary tag. patch_hygiene is always secondary.
SECONDARY_TAGS = ["tool_format_leak", "patch_hygiene"]  # detected and kept in `tags`, never chosen as primary
TAGS = PRIMARY_TAGS + ["patch_hygiene"]
# Import roots that belong to the repo under test. A missing module under one of these is a task failure
# (the fix may create it); a missing module anywhere else is the sandbox's fault (env_blocked).
OWN_IMPORT_ROOTS = {"fastapi", "rich", "requests", "httpx", "tests", "docs_src", "scripts", "conftest", "utils"}
GRAPH_TOOLS = {"search_similar_code", "get_code_neighbors", "get_code_subgraph"}
EDIT_TOOLS = {"edit_file", "write_file"}
HYGIENE_NEW = re.compile(r"repro|reproduce|scratch|debug|check|tmp|notes", re.I)
HYGIENE_CFG = {"conftest.py", "pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini"}
PYTEST_VALUE_FLAGS = {"-k", "-m", "-p", "-c", "-o", "-W", "--maxfail", "--tb", "--rootdir", "--deselect",
                      "--ignore", "--timeout", "--junitxml", "--durations", "-n", "--basetemp"}
OUTSIDE_RE = re.compile(r"(?:^|[\s\"'=:(])/(?:usr|opt|wheels|etc|var|home|root)(?:/|\s|\"|'|$)")
INSTALL_RE = re.compile(r"\bpip3?\s+install\b|\buv\s+pip\b|\bcurl\b|\bwget\b")
SUITE_RE = re.compile(r"unittest\s+discover")
IMPORT_ERR_RE = re.compile(r"ModuleNotFoundError: No module named|ImportError")
MISSING_MOD_RE = re.compile(r"(?:ModuleNotFoundError|ImportError)\b[^\n]*?No module named ['\"]([^'\"\s]+)['\"]")
SITE_RE = re.compile(r"/site-packages/(?!_pytest|pluggy|pytest)")
COLLECT_CTX_RE = re.compile(r"errors? during collection|ERROR collecting|^ERROR\s+\S+\.py\s+-\s", re.MULTILINE)
COLLECT_ERR_RE = re.compile(
    r"^(?:ERROR\s+\S+.*?\s-\s+|E\s+)(NameError|AttributeError|SyntaxError|IndentationError|ImportError"
    r"|ModuleNotFoundError)\b([^\n]*)", re.MULTILINE)
# Sandbox faults seen at collection/setup (baseline code, not the agent's patch): a starlette too new for the
# fastapi snapshot, and a broken pytest-httpbin fixture.
KWARG_TYPEERR_RE = re.compile(r"^E?\s*TypeError:[^\n]*got an unexpected keyword argument '(?:on_startup|on_shutdown)'",
                              re.MULTILINE)
KWARG_FRAME_RE = re.compile(r"fastapi/routing\.py|starlette")
HTTPBIN_RE = re.compile(r"recursive dependency involving fixture 'httpbin' detected")
IMPORT_ROOT_RE = re.compile(r"(?:No module named|cannot import name [^\n]*? from)\s+['\"]([^'\".\s]+)")
TEST_IMPORT_RE = re.compile(r"^\+\s*from\s+(\w+)[\w.]*\s+import\s")
TEST_IMPORT2_RE = re.compile(r"^\+\s*import\s+(\w+[\w.]*(?:\s+as\s+\w+)?(?:\s*,\s*\w+[\w.]*(?:\s+as\s+\w+)?)*)\s*(?:#.*)?$")
# import name -> normalised distribution name, where they differ
IMPORT_ALIASES = {"yaml": "pyyaml", "pil": "pillow", "dateutil": "python_dateutil", "bs4": "beautifulsoup4",
                  "attr": "attrs", "jose": "python_jose", "multipart": "python_multipart", "jwt": "pyjwt",
                  "dotenv": "python_dotenv", "markdown_it": "markdown_it_py", "_pytest": "pytest",
                  "pydantic_core": "pydantic_core", "sklearn": "scikit_learn", "cv2": "opencv_python"}
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
LEAK_CALL_RE = re.compile(r"call:[a-z_]+\{")
LEAK_OPEN = "<|tool_call>"
LEAK_MARK = "tool_call|>"
RUN_DIR_RE = re.compile(r"/automl/(v\d+)/([^/_]+)_[^/]*/?$")
RUN_FIELDS = ["tier", "results_dir", "passed", "n", "pass_ids", "mean_min", "p90_min", "max_time_stops",
              "call_cap_stops", "empty_patches", "calls_before_edit", "tokens_k", "fail_tags"]
FAIL_FIELDS = ["task", "repo", "difficulty", "primary_tag", "all_tags", "version", "tier", "run", "tool_leaks"]
DEV_FAMILY = {"dev1", "dev2", "dev"}


# ---------- file helpers (all tolerant of missing/bad files) ----------

def read_text(p):
    try:
        return Path(p).read_text(errors="replace")
    except OSError:
        return ""


def read_json(p, default=None):
    try:
        return json.loads(Path(p).read_text())
    except (OSError, ValueError):
        return default


def read_jsonl(p):
    out = []
    for line in read_text(p).splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def default_root():
    return Path(os.environ.get("SCORE_ROOT") or Path(__file__).resolve().parents[2])


def read_caps(rdir):
    txt = read_text(Path(rdir) / "command.txt")
    calls = re.search(r"--max-tool-calls[ =](\d+)", txt)
    mins = re.search(r"--max-time-minutes[ =](\d+(?:\.\d+)?)", txt)
    return (int(calls.group(1)) if calls else 28), (float(mins.group(1)) if mins else 8.0)


# ---------- patch + path helpers ----------

def is_test_path(p):
    parts = p.replace("\\", "/").split("/")
    base = parts[-1]
    return (any(x in ("tests", "test") for x in parts[:-1]) or base == "conftest.py"
            or (base.startswith("test_") and base.endswith(".py")) or base.endswith("_test.py"))


def patch_info(text):
    """Return (all paths, set of new-file paths) of a unified diff."""
    paths, new = set(), set()
    for block in re.split(r"(?m)^(?=diff --git )", text):
        m = re.match(r"diff --git a/(\S+) b/(\S+)", block)
        if m and re.search(r"(?m)^new file mode", block):
            new.add(m.group(2))
        if m:
            paths.update(m.groups())
    paths.update(re.findall(r"(?m)^--- a/(\S+)", text))
    paths.update(re.findall(r"(?m)^\+\+\+ b/(\S+)", text))
    return paths, new


def gold_paths(root):
    """instance_id -> set of gold file paths (content is dropped immediately)."""
    out = {}
    for row in read_jsonl(Path(root) / "data" / "tasks.jsonl"):
        out[row.get("instance_id")] = patch_info(row.get("patch") or "")[0]
    return out


def norm_dist(name):
    return re.sub(r"[-.]+", "_", name.lower())


class StaticEnv:
    """Per-task, agent-independent check: does the task's test_patch import a third-party module with no wheel?

    Read at `score.py show` time, so adding wheels to data/wheels later unblocks tasks. test_patch text is
    parsed in memory and never stored or printed; only module names are kept (cached per task)."""

    def __init__(self, root):
        self.root = Path(root)
        self._wheels = None
        self._rows = None
        self._cache = {}

    def wheels(self):
        if self._wheels is None:
            d = self.root / "data" / "wheels"
            self._wheels = ({norm_dist(f.name.split("-")[0]) for f in d.iterdir() if f.name.endswith(".whl")}
                            if d.is_dir() else None)
        return self._wheels

    def row(self, tid):
        if self._rows is None:
            self._rows = {}
            for r in read_jsonl(self.root / "data" / "tasks.jsonl"):
                self._rows[r.get("instance_id")] = (str(r.get("repo") or ""), r.get("test_patch") or "")
        return self._rows.get(tid, ("", ""))

    @staticmethod
    def imported_modules(test_patch):
        """Top-level module names imported on added lines of .py files in a unified diff."""
        mods = set()
        for block in re.split(r"(?m)^(?=diff --git )", test_patch):
            head = re.match(r"diff --git a/(\S+) b/(\S+)", block)
            if head and not head.group(2).endswith(".py"):
                continue
            for line in block.splitlines():
                m = TEST_IMPORT_RE.match(line)
                if m:
                    mods.add(m.group(1))
                    continue
                m = TEST_IMPORT2_RE.match(line)
                if m:
                    mods.update(part.strip().split()[0].split(".")[0] for part in m.group(1).split(","))
        return mods

    def missing(self, tid):
        """Sorted third-party top-level modules imported by the task's tests that have no wheel."""
        if tid in self._cache:
            return self._cache[tid]
        wheels = self.wheels()
        repo, tp = self.row(tid)
        out = []
        if wheels is not None and tp:
            own = set(OWN_IMPORT_ROOTS) | {norm_dist(repo.split("/")[-1]), norm_dist(str(tid).rsplit("_", 1)[0])}
            for m in sorted(self.imported_modules(tp)):
                if m in sys.stdlib_module_names or norm_dist(m) in own:
                    continue
                if (IMPORT_ALIASES.get(norm_dist(m)) or norm_dist(m)) not in wheels and norm_dist(m) not in wheels:
                    out.append(m)
        self._cache[tid] = out
        return out

    def blocked(self, tid):
        return bool(self.missing(tid))


# ---------- trace parsing ----------

def trace_calls(trace):
    """Ordered list of (name, args dict, status-is-error) for every tool call."""
    calls = []
    for step in (trace or {}).get("steps") or []:
        if not isinstance(step, dict):
            continue
        obs = step.get("observation")
        content = obs.get("content") if isinstance(obs, dict) else obs
        text = content if isinstance(content, str) else json.dumps(content) if content is not None else ""
        err = bool(re.search(r'"status":\s*"error"', text))
        for tc in step.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            args = tc.get("arguments")
            calls.append((str(tc.get("function_name") or ""), args if isinstance(args, dict) else {}, err))
    return calls


def first_edit_index(calls):
    for i, (name, _a, _e) in enumerate(calls):
        if name in EDIT_TOOLS:
            return i
    return None


def pytest_full_suite(cmd):
    for seg in re.split(r"&&|\|\||;|\|", cmd):
        try:
            toks = shlex.split(seg)
        except ValueError:
            toks = seg.split()
        while toks and re.match(r"\w+=", toks[0]):
            toks = toks[1:]
        if toks[:2] in (["uv", "run"], ["poetry", "run"]):
            toks = toks[2:]
        if toks[:1] in (["pytest"], ["py.test"]):
            args = toks[1:]
        elif toks and toks[0].startswith("python") and toks[1:3] == ["-m", "pytest"]:
            args = toks[3:]
        else:
            continue
        pos, skip = [], False
        for t in args:
            if skip:
                skip = False
            elif t in PYTEST_VALUE_FLAGS:
                skip = True
            elif not t.startswith("-"):
                pos.append(t)
        if not pos or pos[-1] in (".", "./", "tests", "tests/", "test", "test/"):
            return True
    return False


def count_leaks(text):
    """Number of tool calls written as plain text (`<tool_call|>call:name{...}<tool_call|>`) in `text`.

    ANSI codes are stripped and wrapped lines joined first, so a marker split by the terminal wrap still
    matches. Only a count is kept, never the text."""
    text = ANSI_RE.sub("", text or "").replace("\r", "").replace("\n", "")
    n = len(LEAK_CALL_RE.findall(text))
    if n:
        return n
    n = text.count(LEAK_OPEN)
    if n:
        return n
    return (text.count(LEAK_MARK) + 1) // 2  # open + close marker per leaked call


def trace_agent_text(trace):
    """Concatenated text of every agent step message in a trace (used only for leak counting)."""
    parts = []
    for step in (trace or {}).get("steps") or []:
        if isinstance(step, dict) and step.get("source") == "agent" and isinstance(step.get("message"), str):
            parts.append(step["message"] + "\n")
    return "".join(parts)


def tool_leaks(rdir, tid, trace):
    """Leak count for a task: the larger of the run-log count and the trace assistant-text count."""
    return max(count_leaks(read_text(Path(rdir) / "logs" / f"{tid}.log")), count_leaks(trace_agent_text(trace)))


def norm_cmd(cmd):
    return re.sub(r"\s+", " ", re.sub(r"\d+", "0", cmd.lower())).strip()


# ---------- failure tagging ----------

def missing_foreign_module(log):
    """True when the log shows `No module named 'X'` and X's top-level package is not one of the repo's own."""
    return any(m.split(".")[0] not in OWN_IMPORT_ROOTS for m in MISSING_MOD_RE.findall(log))


def sandbox_fault_log(log):
    """True for a collection/setup failure caused by the sandbox install, whatever the agent patched."""
    if KWARG_TYPEERR_RE.search(log) and COLLECT_CTX_RE.search(log) and KWARG_FRAME_RE.search(log):
        return True
    return bool(HTTPBIN_RE.search(log))


def collection_bad_edit(log, own_roots):
    """True when the test log shows a collection-time error that a broken edit causes (not a failing assertion)."""
    if not COLLECT_CTX_RE.search(log):
        return False
    for kind, rest in COLLECT_ERR_RE.findall(log):
        if kind not in ("ImportError", "ModuleNotFoundError"):
            return True
        m = IMPORT_ROOT_RE.search(rest)
        if m and norm_dist(m.group(1)) in own_roots:
            return True
    return False


def tag_task(row, rdir, calls, gold, max_calls, max_min, env_static=False, leaks=0):
    """Return the ordered tag list for an unresolved task (empty for resolved). tags[0] is the primary tag.

    env_static: the task's tests need a module with no wheel (see StaticEnv); env_blocked whatever the agent did.
    leaks: tool calls the model wrote as plain text. tool_format_leak is primary when the task ended with an
    empty patch while budget was left (it replaces understanding_failure there), else secondary."""
    if row.get("resolved"):
        return []
    tid = row.get("instance_id")
    rdir = Path(rdir)
    log = read_text(rdir / "test_outputs" / f"{tid}.log")
    patch = read_text(rdir / "patches" / f"{tid}.patch")
    size = row.get("agent_patch_size") or 0
    paths, new_files = patch_info(patch)
    tags = set()
    if (env_static or (IMPORT_ERR_RE.search(log) and SITE_RE.search(log)) or missing_foreign_module(log)
            or sandbox_fault_log(log)):
        tags.add("env_blocked")
    own_roots = {norm_dist(x) for x in OWN_IMPORT_ROOTS} | {norm_dist(str(row.get("repo") or "x/x").split("/")[-1]),
                                                              norm_dist(str(tid).rsplit("_", 1)[0])}
    broken_collect = (size > 0 or bool(patch.strip())) and collection_bad_edit(log, own_roots)
    edit_errors = sum(1 for n, _a, e in calls if n == "edit_file" and e)
    if (re.search(r"SyntaxError|IndentationError", log) or "Failed to apply agent patch" in str(row.get("error"))
            or edit_errors >= 3 or broken_collect):
        tags.add("bad_edit")
    cmds = [str(a.get("command") or "") for n, a, _e in calls if n == "run_command"]
    normed = [norm_cmd(c) for c in cmds if c.strip()]
    fe = first_edit_index(calls)
    if ((row.get("tool_calls") or 0) >= max_calls or (row.get("duration_seconds") or 0) >= 0.95 * max_min * 60
            or (fe is not None and fe > 14) or any(normed.count(c) >= 3 for c in set(normed))):
        tags.add("too_much_iteration")
    wts = any(n in GRAPH_TOOLS for n, _a, _e in calls)
    wts = wts or any(pytest_full_suite(c) or SUITE_RE.search(c) or OUTSIDE_RE.search(c) or INSTALL_RE.search(c)
                     for c in cmds)
    wts = wts or any(n in EDIT_TOOLS and is_test_path(str(a.get("filepath") or "")) for n, a, _e in calls)
    if wts:
        tags.add("wrong_tool_selection")
    src = {p for p in paths if not is_test_path(p)}
    gold_set = gold.get(tid)
    budget_left = ((row.get("tool_calls") or 0) < max_calls
                   and (row.get("duration_seconds") or 0) < 0.95 * max_min * 60)
    leak_primary = leaks >= 1 and size == 0 and budget_left
    if leaks >= 1:
        tags.add("tool_format_leak")
    if size == 0:
        if not tags & {"too_much_iteration", "env_blocked"} and not leak_primary:
            tags.add("understanding_failure")
    elif gold_set and paths and not (src & gold_set):
        tags.add("understanding_failure")
    if (any(HYGIENE_NEW.search(os.path.basename(p)) for p in new_files)
            or any(os.path.basename(p) in HYGIENE_CFG for p in paths)):
        tags.add("patch_hygiene")
    if not tags - ({"patch_hygiene"} | (set() if leak_primary else {"tool_format_leak"})):
        # non-empty patch, overlaps gold (or gold unknown), no primary tag matched (secondary tags may be present)
        tags.add("wrong_fix")
    out = [t for t in PRIMARY_TAGS if t in tags and (t != "tool_format_leak" or leak_primary)]
    return out + [t for t in SECONDARY_TAGS if t in tags and t not in out]


# ---------- scoring ----------

def score_run(rdir, root):
    rdir = Path(rdir)
    rows = read_jsonl(rdir / "task_results.jsonl")
    max_calls, max_min = read_caps(rdir)
    gold = gold_paths(root)
    senv = StaticEnv(root)
    tasks, tokens = [], 0
    for row in rows:
        tid = row.get("instance_id")
        trace = read_json(rdir / "traces" / f"trace_{tid}.json", {}) or {}
        calls = trace_calls(trace)
        fm = trace.get("final_metrics") if isinstance(trace, dict) else None
        if isinstance(fm, dict):
            tokens += fm.get("total_tokens") or 0
        leaks = tool_leaks(rdir, tid, trace)
        tags = tag_task(row, rdir, calls, gold, max_calls, max_min,
                        env_static=not row.get("resolved") and senv.blocked(tid), leaks=leaks)
        tasks.append({"id": tid, "resolved": bool(row.get("resolved")), "minutes": (row.get("duration_seconds") or 0) / 60,
                      "tool_calls": row.get("tool_calls") or 0, "cbe": first_edit_index(calls),
                      "tags": tags, "primary": tags[0] if tags else None, "tool_leaks": leaks,
                      "dur": row.get("duration_seconds") or 0, "patch": row.get("agent_patch_size") or 0})
    n = len(tasks)
    durs = sorted(t["dur"] for t in tasks)
    cbe = [t["cbe"] for t in tasks if t["cbe"] is not None]
    counts = {}
    for t in tasks:
        if t["primary"]:
            counts[t["primary"]] = counts.get(t["primary"], 0) + 1
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], PRIMARY_TAGS.index(kv[0])))
    return {
        "passed": sum(t["resolved"] for t in tasks), "n": n,
        "pass_ids": sorted(t["id"] for t in tasks if t["resolved"]),
        "mean_min": round(sum(durs) / n / 60, 1) if n else 0.0,
        "p90_min": round(durs[max(0, math.ceil(0.9 * n) - 1)] / 60, 1) if n else 0.0,
        "max_time_stops": sum(t["dur"] >= 0.95 * max_min * 60 for t in tasks),
        "call_cap_stops": sum(t["tool_calls"] >= max_calls for t in tasks),
        "empty_patches": sum(t["patch"] == 0 for t in tasks),
        "calls_before_edit": round(sum(cbe) / len(cbe), 1) if cbe else None,
        "tokens_k": round(tokens / 1000, 1),
        "fail_tags": dict(ordered),
        "tasks": tasks,
    }


def parse_path(rdir):
    m = RUN_DIR_RE.search(str(Path(rdir).resolve()))
    return (m.group(1), m.group(2)) if m else ("-", "-")


def fmt_show(res, version, tier, with_tasks):
    cbe = "n/a" if res["calls_before_edit"] is None else res["calls_before_edit"]
    tags = " ".join(f"{k}={v}" for k, v in res["fail_tags"].items()) or "-"
    items = [("version", version), ("tier", tier), ("passed", res["passed"]), ("n", res["n"]),
             ("pass_ids", ",".join(res["pass_ids"])), ("mean_min", res["mean_min"]), ("p90_min", res["p90_min"]),
             ("max_time_stops", res["max_time_stops"]), ("call_cap_stops", res["call_cap_stops"]),
             ("empty_patches", res["empty_patches"]), ("calls_before_edit", cbe), ("tokens_k", res["tokens_k"]),
             ("fail_tags", tags)]
    lines = ["---"] + [f"{k + ':':<19}{v}" for k, v in items]
    if with_tasks:
        lines += ["", f"{'id':<20}{'resolved':<10}{'min':<7}{'calls':<7}{'pre_edit':<10}{'primary':<24}{'leaks':<7}tags"]
        for t in res["tasks"]:
            lines.append(f"{t['id']:<20}{str(t['resolved']).lower():<10}{t['minutes']:<7.1f}{t['tool_calls']:<7}"
                         f"{'-' if t['cbe'] is None else t['cbe']:<10}{t['primary'] or '-':<24}"
                         f"{t.get('tool_leaks', 0):<7}{','.join(t['tags']) or '-'}")
    return "\n".join(lines)


def rel_to_root(rdir, root):
    p = Path(rdir).resolve()
    try:
        return str(p.relative_to(Path(root).resolve()))
    except ValueError:
        return str(p)


def update_meta(root, version, rdir, tier, res):
    path = Path(root) / "automl" / "versions" / version / "meta.json"
    meta = read_json(path, None)
    if not isinstance(meta, dict):
        meta = {}
    meta.setdefault("version", version)
    runs = meta.get("runs")
    if not isinstance(runs, list):
        runs = meta["runs"] = []
    key = rel_to_root(rdir, root)
    rec = {"tier": tier, "results_dir": key}
    rec.update({k: res[k] for k in RUN_FIELDS[2:]})
    rec["per_task"] = {t["id"]: {"resolved": t["resolved"], "primary": t["primary"], "tags": t["tags"],
                                "tool_leaks": t.get("tool_leaks", 0)}
                       for t in res["tasks"]}
    for i, r in enumerate(runs):
        if isinstance(r, dict) and r.get("results_dir") == key:
            runs[i] = rec
            break
    else:
        runs.append(rec)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(meta, indent=2) + "\n")


def cmd_show(a, root):
    pv, pt = parse_path(a.results_dir)
    version, tier = a.version or pv, a.tier or pt
    res = score_run(a.results_dir, root)
    print(fmt_show(res, version, tier, a.tasks))
    if a.version and not a.no_meta:
        update_meta(root, a.version, a.results_dir, tier, res)
        write_failures_tsv(root, failure_rows(root))
    return 0


# ---------- failure registry + review ----------

def load_metas(root):
    """[(version, runs list)] from every automl/versions/*/meta.json, sorted by file path."""
    metas = []
    for p in sorted((Path(root) / "automl" / "versions").glob("*/meta.json")):
        m = read_json(p)
        if isinstance(m, dict) and isinstance(m.get("runs"), list):
            metas.append((str(m.get("version") or p.parent.name), m["runs"]))
    return metas


def load_difficulty(root):
    try:
        with open(Path(root) / "automl" / "task_classes.csv", newline="") as f:
            return {r.get("task"): (r.get("difficulty") or "") for r in csv.DictReader(f)}
    except OSError:
        return {}


def run_failures(run):
    """[(task, primary or 'untagged', tags list)] for every unresolved per_task entry of a run record."""
    out = []
    pt = run.get("per_task") if isinstance(run, dict) else None
    for tid, v in (pt.items() if isinstance(pt, dict) else []):
        if isinstance(v, dict) and v.get("resolved") is False:
            out.append((tid, v.get("primary") or "untagged", list(v.get("tags") or [])))
    return out


def failure_rows(root, metas=None):
    """Registry rows (lists of strings, FAIL_FIELDS order): one per failed task per run, sorted."""
    metas = load_metas(root) if metas is None else metas
    diff = load_difficulty(root)
    rows = []
    for ver, runs in metas:
        for r in runs:
            if not isinstance(r, dict):
                continue
            run = os.path.basename(str(r.get("results_dir") or "").rstrip("/"))
            tier = str(r.get("tier") or "")
            pt = r.get("per_task") if isinstance(r.get("per_task"), dict) else {}
            for tid, prim, tags in run_failures(r):
                tid = str(tid)
                leaks = (pt.get(tid) or {}).get("tool_leaks")  # absent in old meta.json files
                rows.append([tid, tid.split("_")[0], diff.get(tid, ""), prim, ",".join(tags), ver, tier, run,
                             "" if leaks is None else leaks])
    rows.sort(key=lambda x: (x[5], x[6], x[7], x[0]))
    return rows


def write_failures_tsv(root, rows):
    path = Path(root) / "automl" / "failures.tsv"
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = lambda v: re.sub(r"[\t\r\n]", " ", str(v))  # noqa: E731
    lines = ["\t".join(clean(v) for v in r) for r in [FAIL_FIELDS] + rows]
    with open(path, "w", newline="") as f:
        f.write("\n".join(lines) + "\n")


def tag_rank(tag):
    return PRIMARY_TAGS.index(tag) if tag in PRIMARY_TAGS else len(PRIMARY_TAGS)


def dominant_tag(tags):
    counts = {}
    for t in tags:
        counts[t] = counts.get(t, 0) + 1
    return min(counts, key=lambda t: (-counts[t], tag_rank(t), t))


def scope_runs(metas, version):
    """[(version, run record)] in report scope; None when --version has no dev-family run."""
    if not version:
        return [(v, r) for v, runs in metas for r in runs if isinstance(r, dict)]
    best = None
    for ver, runs in metas:
        if ver != version:
            continue
        for i, r in enumerate(runs):
            if isinstance(r, dict) and r.get("tier") in DEV_FAMILY:
                k = (os.path.basename(str(r.get("results_dir") or "").rstrip("/")), i)
                if best is None or k > best[0]:
                    best = (k, ver, r)
    return None if best is None else [(best[1], best[2])]


def cmd_failures(a, root):
    metas = load_metas(root)
    if not a.no_write:
        write_failures_tsv(root, failure_rows(root, metas))
    scope = scope_runs(metas, a.version)
    if scope is None:
        print(f"no dev/dev1/dev2 run for {a.version}")
        return 0
    if a.version:
        v, r = scope[0]
        label = f"{v} {r.get('tier')} {r.get('results_dir')}"
    else:
        label = "all versions"
    prims = {}  # task -> primary tags seen in scope
    hygiene, leakers = set(), set()  # failed tasks in scope carrying a secondary tag
    for _v, r in scope:
        for tid, prim, tags in run_failures(r):
            prims.setdefault(tid, []).append(prim)
            if "patch_hygiene" in tags:
                hygiene.add(tid)
            if "tool_format_leak" in tags and prim != "tool_format_leak":
                leakers.add(tid)
    group = {tid: dominant_tag(p) for tid, p in prims.items()}
    by_tag = {}
    for tid, tag in group.items():
        by_tag.setdefault(tag, []).append(tid)
    order = sorted(by_tag, key=lambda t: (-len(by_tag[t]), tag_rank(t), t))
    focus = next((t for t in order if t != "env_blocked"), "none")
    diff = load_difficulty(root)
    total = len(group)
    items = [("scope", label), ("failed_tasks", f"{total} distinct")]
    if a.focus:
        items.append(("focus_tag", focus))
    lines = ["---"] + [f"{k + ':':<19}{v}" for k, v in items]
    lines += ["", f"{'tag':<23}{'tasks':<7}{'share':<7}{'easy':<6}{'med':<5}{'hard':<6}example_ids"]
    for tag in order:
        ids = sorted(by_tag[tag])
        lv = [diff.get(t, "") for t in ids]
        lines.append(f"{tag:<23}{len(ids):<7}{len(ids) / total:<7.2f}{lv.count('easy'):<6}"
                     f"{lv.count('medium'):<5}{lv.count('hard'):<6}{','.join(ids[:3])}")
    lines.append(f"secondary tags (not primary): patch_hygiene={len(hygiene)} tool_format_leak={len(leakers)}")
    lines.append("env_blocked (excluded from focus): " + (", ".join(sorted(by_tag.get("env_blocked", []))) or "-"))
    vers, allp = {}, {}
    for ver, runs in metas:
        for r in runs:
            for tid, prim, _tags in run_failures(r):
                vers.setdefault(tid, set()).add(ver)
                allp.setdefault(tid, []).append(prim)
    pers = [f"{t} ({dominant_tag(allp[t])})" for t in sorted(vers) if len(vers[t]) >= 3]
    lines.append("persistent (failed in >= 3 versions): " + (", ".join(pers) or "-"))
    print("\n".join(lines))
    return 0


def side_outcomes(dirs):
    votes = {}
    for d in dirs:
        for row in read_jsonl(Path(d) / "task_results.jsonl"):
            votes.setdefault(row.get("instance_id"), []).append(bool(row.get("resolved")))
    return {t: sum(v) * 2 > len(v) for t, v in votes.items()}


def cmd_compare(a, root):
    best, cand = side_outcomes(a.best), side_outcomes(a.cand)
    common = sorted(set(best) & set(cand))
    wins = [t for t in common if not best[t] and cand[t]]
    losses = [t for t in common if best[t] and not cand[t]]
    print(f"---\n{'common:':<19}{len(common)}\n{'wins:':<19}{len(wins)}\n{'losses:':<19}{len(losses)}\n"
          f"{'net:':<19}{len(wins) - len(losses)}\n{'win_ids:':<19}{','.join(wins)}\n"
          f"{'loss_ids:':<19}{','.join(losses)}")
    return 0


def write_csv(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def latest_by_tier(runs):
    best = {}
    for i, r in enumerate(runs):
        if not isinstance(r, dict):
            continue
        k = (os.path.basename(str(r.get("results_dir", "")).rstrip("/")), i)
        if r.get("tier") not in best or k > best[r["tier"]][0]:
            best[r["tier"]] = (k, r)
    return {t: v[1] for t, v in best.items()}


def cmd_csv(a, root):
    base = Path(root) / "automl"
    out = base / "scoreboard"
    out.mkdir(parents=True, exist_ok=True)
    try:
        with open(base / "results.tsv", newline="") as f:
            tsv = [r for r in csv.reader(f, delimiter="\t")]
    except OSError:
        tsv = []
    write_csv(out / "versions.csv", tsv[0] if tsv else [], tsv[1:])
    metas = load_metas(root)
    run_rows = []
    for ver, runs in metas:
        for r in runs:
            if isinstance(r, dict):
                vals = [r.get(k) for k in RUN_FIELDS]
                vals[RUN_FIELDS.index("pass_ids")] = ",".join(r.get("pass_ids") or [])
                vals[RUN_FIELDS.index("fail_tags")] = " ".join(f"{k}={v}" for k, v in (r.get("fail_tags") or {}).items())
                run_rows.append([ver] + ["" if v is None else v for v in vals])
    write_csv(out / "runs.csv", ["version"] + RUN_FIELDS, run_rows)
    cols, cells, ids = [], {}, set()
    for ver, runs in metas:
        for tier, r in sorted(latest_by_tier(runs).items()):
            col = f"{ver}:{tier}"
            cols.append(col)
            for tid, pt in (r.get("per_task") or {}).items():
                ids.add(tid)
                cells[(tid, col)] = 1 if pt.get("resolved") else 0
    write_csv(out / "tasks.csv", ["task"] + cols,
              [[t] + [cells.get((t, c), "") for c in cols] for t in sorted(ids)])
    vers = [v for v, _ in metas]
    dev = {v: latest_by_tier(runs).get("dev") for v, runs in metas}
    rows = [[tag] + [(dev[v].get("fail_tags") or {}).get(tag, 0) if dev[v] else "" for v in vers] for tag in PRIMARY_TAGS]
    write_csv(out / "tags.csv", ["tag"] + vers, rows)
    write_csv(out / "failures.csv", FAIL_FIELDS, failure_rows(root, metas))
    print(f"wrote {out}")
    return 0


def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", help="repo root override (default: this file's repo, or $SCORE_ROOT)")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("show", parents=[common])
    s.add_argument("results_dir")
    s.add_argument("--version")
    s.add_argument("--tier")
    s.add_argument("--tasks", action="store_true")
    s.add_argument("--no-meta", action="store_true")
    c = sub.add_parser("compare", parents=[common])
    c.add_argument("--best", nargs="+", required=True)
    c.add_argument("--cand", nargs="+", required=True)
    sub.add_parser("csv", parents=[common])
    f = sub.add_parser("failures", parents=[common])
    f.add_argument("--version")
    f.add_argument("--focus", action="store_true")
    f.add_argument("--no-write", action="store_true")
    a = ap.parse_args(argv)
    root = Path(a.root) if a.root else default_root()
    return {"show": cmd_show, "compare": cmd_compare, "csv": cmd_csv,
            "failures": cmd_failures}[a.cmd](a, root)


if __name__ == "__main__":
    sys.exit(main())
