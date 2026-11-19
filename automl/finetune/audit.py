"""Audit external fine-tune data. Read-only on data dir.

Run: uv run --with pyarrow --with pandas python -I automl/finetune/audit.py data/finetune_external
Output: build/finetune/audit.json + short stdout summary.
nexaaii_adapter = format reference only, reported, never counted.
"""
import collections
import glob
import hashlib
import json
import os
import re
import sys
import time
from multiprocessing import Pool

import pyarrow.parquet as pq

ROOT = os.getcwd()
OUT = os.path.join(ROOT, "build", "finetune", "audit.json")
TASKS = os.path.join(ROOT, "data", "tasks.jsonl")

# our toolset: bash, view file, str_replace, create, submit
MAPPABLE = {"bash", "view", "str_replace", "create", "submit"}


# ---------------------------------------------------------------- leak guard
def norm_lines(text):
    """Yield non-trivial lines (stripped, 30+ chars) from text or a diff."""
    for ln in text.splitlines():
        s = ln.strip()
        if s[:1] in "+-" and not s.startswith(("+++", "---")):
            s = s[1:].strip()
        if s.startswith(("+++", "---", "@@", "diff --git", "index ")):
            continue
        if len(s) < 30:
            continue
        if sum(c.isalnum() for c in s) < 15:
            continue
        if s.startswith("import ") or (s.startswith("from ") and " import " in s):
            continue  # boilerplate imports: false positives
        yield s


def load_tasks():
    ids, repos, lines = set(), collections.Counter(), set()
    with open(TASKS) as f:
        for ln in f:
            if not ln.strip():
                continue
            t = json.loads(ln)
            ids.add(t["instance_id"])
            repos[t["repo"]] += 1
            for k in ("patch", "test_patch"):
                lines.update(norm_lines(t.get(k) or ""))
    return ids, repos, lines


TASK_IDS, TASK_REPOS, LEAK_LINES = load_tasks()
REPO_EXACT = {r.lower() for r in TASK_REPOS}
# extra watch names: fastapi depends on starlette
REPO_NAMES = {r.split("/")[-1].lower() for r in TASK_REPOS} | {"starlette"}


def repo_flags(repo):
    r = (repo or "").lower()
    exact = r in REPO_EXACT
    name = r.split("/")[-1] in REPO_NAMES
    return exact, name


def leak_line_hit(texts):
    for t in texts:
        for s in norm_lines(t):
            if s in LEAK_LINES:
                return True
    return False


# ---------------------------------------------------------------- per source
def walk_strings(o, out):
    if isinstance(o, str):
        out.append(o)
    elif isinstance(o, list):
        for x in o:
            walk_strings(x, out)
    elif isinstance(o, dict):
        for v in o.values():
            walk_strings(v, out)


def smith_repo(iid):
    # owner__repo.hash.mutation
    head = iid.split(".")[0]
    if "__" in head:
        o, r = head.split("__", 1)
        return f"{o}/{r}"
    return head


def smith_row(r):
    msgs = json.loads(r["messages"])
    tools, texts = [], [r["patch"] or ""]
    for m in msgs:
        walk_strings({k: v for k, v in m.items() if k != "tool_calls"}, texts)
        if m.get("role") == "assistant" and not m.get("tool_calls") and isinstance(m.get("content"), str):
            # XML-style function call in plain content (mixed rows inside the tool split)
            c = m["content"]
            for fm in FN_RE.finditer(c):
                name = fm.group(1)
                if name == "str_replace_editor":
                    cm = PARAM_CMD_RE.search(c[fm.end():])
                    name += ":" + (cm.group(1) if cm else "?")
                tools.append(name)
        for tc in m.get("tool_calls") or []:
            fn = tc.get("function") or {}
            name = fn.get("name", "?")
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except Exception:
                args = {}
            walk_strings(args, texts)
            if name == "str_replace_editor":
                name = "str_replace_editor:" + str(args.get("command"))
            tools.append(name)
    chars = sum(len(t) for t in texts)
    mapped = []
    for t in tools:
        mapped.append({"bash": "bash", "submit": "submit",
                       "str_replace_editor:view": "view",
                       "str_replace_editor:str_replace": "str_replace",
                       "str_replace_editor:create": "create"}.get(t, "UNMAPPED:" + t))
    return tools, mapped, texts, chars


FN_RE = re.compile(r"<function=([\w\-]+)>")
PARAM_CMD_RE = re.compile(r"<parameter=command>\s*([\w\-]+)\s*</parameter>")


def gym_row(r):
    msgs = r["messages"]
    tools, texts = [], []
    for m in msgs:
        texts.append(m["content"] or "")
        if m["role"] == "assistant":
            for fm in FN_RE.finditer(m["content"] or ""):
                name = fm.group(1)
                if name == "str_replace_editor":
                    seg = m["content"][fm.end():]
                    cm = PARAM_CMD_RE.search(seg)
                    name += ":" + (cm.group(1) if cm else "?")
                tools.append(name)
    mp = {"execute_bash": "bash", "finish": "submit",
          "str_replace_editor:view": "view",
          "str_replace_editor:str_replace": "str_replace",
          "str_replace_editor:create": "create"}
    mapped = [mp.get(t, "UNMAPPED:" + t) for t in tools]
    chars = sum(len(t) for t in texts)
    return tools, mapped, texts, chars


def gym_repo(msgs):
    for m in msgs:
        if m["role"] == "user":
            mm = re.search(r"/workspace/([\w.\-]+?)__([\w.\-]+?)__", m["content"] or "")
            if mm:
                return f"{mm.group(1)}/{mm.group(2)}", f"{mm.group(1)}__{mm.group(2)}"
            break
    return "?", "?"


CMD_NAME_RE = re.compile(r"^([A-Za-z_][\w]*):\n  docstring:", re.M)
_sp_cache = {}


def special_cmds(sp):
    h = hashlib.md5(sp.encode()).hexdigest()
    if h not in _sp_cache:
        _sp_cache[h] = set(CMD_NAME_RE.findall(sp))
    return _sp_cache[h]


FENCE_RE = re.compile(r"```[^\n]*\n(.*?)```", re.S)


def nebius_row(r):
    traj = r["trajectory"]
    tools, texts, specials = [], [], set()
    for m in traj:
        if m["system_prompt"]:
            specials |= special_cmds(m["system_prompt"])
    for m in traj:
        texts.append(m["text"] or "")
        if m["role"] == "ai":
            blocks = FENCE_RE.findall(m["text"] or "")
            if not blocks:
                tools.append("NOCMD")
                continue
            cmd = blocks[-1].strip().split()
            first = cmd[0] if cmd else "NOCMD"
            tools.append(first if first in specials else "bash")
    mp = {"bash": "bash", "submit": "submit", "open": "view", "create": "create"}
    mapped = [mp.get(t, "UNMAPPED:" + t) for t in tools]
    return tools, mapped, texts, sum(len(t) for t in texts)


def process_file(args):
    src, path = args
    pf = pq.ParquetFile(path)
    rows = []
    cols = {"smith": ["messages", "instance_id", "resolved", "traj_id", "patch"],
            "nebius": ["instance_id", "target", "trajectory", "generated_patch"],
            "gym": ["messages"]}[src]
    base = 0
    for batch in pf.iter_batches(batch_size=32, columns=cols):
        for i, r in enumerate(batch.to_pylist()):
            try:
                if src == "smith":
                    iid, repo, res = r["instance_id"], smith_repo(r["instance_id"]), bool(r["resolved"])
                    tools, mapped, texts, chars = smith_row(r)
                    rid = r["traj_id"]
                elif src == "nebius":
                    iid = r["instance_id"]
                    repo = iid.rsplit("-", 1)[0].replace("__", "/")
                    res = bool(r["target"])
                    tools, mapped, texts, chars = nebius_row(r)
                    texts.append(r["generated_patch"] or "")
                    rid = iid
                else:
                    repo, iid = gym_repo(r["messages"])
                    res = True  # file is train.success.parquet
                    tools, mapped, texts, chars = gym_row(r)
                    rid = f"{os.path.basename(path)}#{base + i}"
                ll = leak_line_hit(texts)
                ex, nm = repo_flags(repo)
                rows.append(dict(rid=rid, iid=iid, repo=repo, resolved=res, n_calls=len(tools),
                                 chars=chars, tools=tools, mapped=mapped, leak_line=ll,
                                 id_match=iid in TASK_IDS or any(iid.startswith(t) for t in TASK_IDS),
                                 repo_exact=ex, repo_name=nm))
            except Exception as e:  # keep going, count errors
                rows.append(dict(error=f"{type(e).__name__}: {e}"[:200], file=os.path.basename(path)))
        base += batch.num_rows
    return rows


def pct(xs, p):
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]


def summarize(name, rows):
    errs = [r for r in rows if "error" in r]
    ok = [r for r in rows if "error" not in r]
    tool_hist = collections.Counter(t for r in ok for t in r["tools"])
    res_ok = [r for r in ok if r["resolved"]]
    nm = lambda r: all(m in MAPPABLE for m in r["mapped"]) and r["n_calls"] > 0
    has_submit = lambda r: "submit" in r["mapped"]
    leak = lambda r: r["leak_line"] or r["id_match"] or r["repo_exact"] or r["repo_name"]
    repo_all = collections.Counter(r["repo"] for r in ok)
    repo_res = collections.Counter(r["repo"] for r in res_ok)
    overlap = {}
    for repo, n in repo_all.items():
        ex, nme = repo_flags(repo)
        if ex or nme:
            overlap[repo] = {"rows": n, "resolved": repo_res.get(repo, 0), "exact": ex, "name_only": nme and not ex}
    out = {
        "rows": len(ok), "errors": len(errs), "error_samples": errs[:3],
        "resolved": len(res_ok),
        "tool_hist": dict(tool_hist.most_common()),
        "n_calls": {"median": pct([r["n_calls"] for r in ok], 50), "p90": pct([r["n_calls"] for r in ok], 90),
                    "resolved_median": pct([r["n_calls"] for r in res_ok], 50),
                    "resolved_p90": pct([r["n_calls"] for r in res_ok], 90)},
        "chars": {f"p{p}": pct([r["chars"] for r in ok], p) for p in (10, 50, 90, 99)},
        "n_repos": len(repo_all),
        "top_repos": dict(repo_all.most_common(40)),
        "repo_overlap_with_local_tasks": overlap,
        "leak": {
            "leak_line_rows": sum(r["leak_line"] for r in ok),
            "leak_line_resolved": sum(r["leak_line"] for r in res_ok),
            "id_match_rows": sum(r["id_match"] for r in ok),
            "repo_exact_rows": sum(r["repo_exact"] for r in ok),
            "repo_name_only_rows": sum(r["repo_name"] and not r["repo_exact"] for r in ok),
            "leak_risk_rows_any": sum(bool(leak(r)) for r in ok),
        },
        "resolved_mappable_only": sum(nm(r) for r in res_ok),
        "resolved_mappable_with_submit": sum(nm(r) and has_submit(r) for r in res_ok),
        "resolved_mappable_leak_line_and_id_clean": sum(nm(r) and not (r["leak_line"] or r["id_match"]) for r in res_ok),
        "FINAL_clean_resolved_mappable": sum(nm(r) and not leak(r) for r in res_ok),
        "FINAL_clean_resolved_mappable_with_submit": sum(nm(r) and not leak(r) and has_submit(r) for r in res_ok),
        "unmapped_tools_in_resolved": dict(collections.Counter(
            m for r in res_ok for m in set(r["mapped"]) if m not in MAPPABLE).most_common(20)),
        "resolved_final_calls_median": pct([r["n_calls"] for r in res_ok if nm(r) and not leak(r)], 50),
        "resolved_final_calls_p90": pct([r["n_calls"] for r in res_ok if nm(r) and not leak(r)], 90),
        "clean_ids": [r["rid"] for r in res_ok if nm(r) and not leak(r) and has_submit(r)],
        "leak_risk_ids_sample": [r["rid"] for r in ok if leak(r)][:20],
    }
    return out


def nexa(d):
    rep = {"note": "format reference only, NOT counted as training data"}
    p = os.path.join(d, "nexaaii_adapter", "train_sample.jsonl")
    if os.path.exists(p):
        rows = [json.loads(l) for l in open(p) if l.strip()]
        rep["sample_rows"] = len(rows)
        rep["keys"] = sorted({k for r in rows for k in r})
        rep["repos"] = dict(collections.Counter(r.get("repo") for r in rows))
        rep["text_chars_median"] = pct([len(r.get("text", "")) for r in rows], 50)
    c = os.path.join(d, "nexaaii_adapter", "adapter_config.json")
    if os.path.exists(c):
        cfg = json.load(open(c))
        rep["adapter"] = {k: cfg.get(k) for k in ("base_model_name_or_path", "r", "lora_alpha", "target_modules", "peft_type")}
    return rep


def main():
    d = os.path.abspath(sys.argv[1])
    t0 = time.time()
    jobs = []
    for src, sub in (("smith", "swe_smith_tool"), ("nebius", "nebius"), ("gym", "swe_gym_sft")):
        for f in sorted(glob.glob(os.path.join(d, sub, "*.parquet"))):
            jobs.append((src, f))
    names = {"smith": "swe_smith_tool", "nebius": "nebius", "gym": "swe_gym_sft"}
    by = collections.defaultdict(list)
    with Pool(min(6, os.cpu_count() or 2)) as pool:
        for (src, f), rows in zip(jobs, pool.imap(process_file, jobs)):
            by[src].extend(rows)
            print(f"  done {os.path.basename(f)}: {len(rows)} rows ({time.time()-t0:.0f}s)", file=sys.stderr, flush=True)
    rep = {
        "local_tasks": {"n": len(TASK_IDS), "repos": dict(TASK_REPOS), "leak_lines": len(LEAK_LINES)},
        "mappable_tools": sorted(MAPPABLE),
        "notes": {
            "swe_gym_resolved": "assumed True for all rows (file is train.success.parquet); repo/iid parsed from /workspace/<owner>__<repo>__<ver>; finish->submit",
            "nebius_tools": "SWE-agent text format: last ``` block first token; names from system prompt COMMANDS are special, rest = bash. open->view, create->create; edit/goto/scroll/search_* are UNMAPPED",
            "swe_smith": "str_replace_editor insert/undo_edit UNMAPPED",
            "leak_clean": "clean = no leak line, no id match, repo not in local task repos (exact owner/name or same repo name)",
        },
        "sources": {names[s]: summarize(names[s], by[s]) for s in ("smith", "nebius", "gym")},
        "nexaaii_adapter": nexa(d),
        "elapsed_s": round(time.time() - t0),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(rep, open(OUT, "w"), indent=1)
    print(f"wrote {OUT}")
    for n, s in rep["sources"].items():
        print(f"{n}: rows={s['rows']} err={s['errors']} resolved={s['resolved']} calls med/p90={s['n_calls']['median']}/{s['n_calls']['p90']} "
              f"chars p50/p90={s['chars']['p50']}/{s['chars']['p90']} repos={s['n_repos']}")
        print(f"   leak={s['leak']} overlap={list(s['repo_overlap_with_local_tasks'])}")
        print(f"   resolved+mappable={s['resolved_mappable_only']} (+submit {s['resolved_mappable_with_submit']}) "
              f"FINAL clean={s['FINAL_clean_resolved_mappable']} (+submit {s['FINAL_clean_resolved_mappable_with_submit']})")
        print(f"   tools={dict(list(s['tool_hist'].items())[:12])}")


if __name__ == "__main__":
    main()
