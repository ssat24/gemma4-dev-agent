#!/usr/bin/env python3
"""Send one finished tier run to Langfuse: one trace per task + one run-summary trace.

usage: .venv/bin/python -I automl/tools/langfuse_upload.py <results_dir> --version vNNN --tier TIER
           [--session ID] [--env autoresearch] [--root PATH] [--limit N] [--dry-run]

Spec: automl/program.md ("Failure tags", "Langfuse (observability, automatic)"). Tags and metrics come
from score.py, so Langfuse shows the same tags as results.tsv. Never sent: gold `patch`, `test_patch`,
hidden test text, system prompt. Only the issue text, the agent's own trace and patch, and a short
tail (<= 1500 chars) of the test log. Trace ids are deterministic (re-upload does not add traces; the
observations of a re-uploaded trace are added again because the SDK cannot set span ids).
"""
import argparse
import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location("score", Path(__file__).resolve().with_name("score.py"))
score = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(score)

ISSUE_MAX, PATCH_MAX, STEP_MAX, LOG_TAIL = 8000, 8000, 2000, 1500
BACKEND = "ollama-cloud gemma4:31b"
THINK_KEYS = ("reasoning_content", "reasoning", "thinking", "thought", "thoughts")
NO_KEYS_MSG = "langfuse: no keys, skipping"


def cut(s, n):
    s = "" if s is None else str(s)
    return s if len(s) <= n else s[:n]


def load_env(root):
    """Read <root>/.env (KEY=VALUE, quotes stripped) into os.environ without overriding; never prints values."""
    for line in score.read_text(Path(root) / ".env").splitlines():
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("\"'"))
    if os.environ.get("LANGFUSE_BASE_URL") and not os.environ.get("LANGFUSE_HOST"):
        os.environ["LANGFUSE_HOST"] = os.environ["LANGFUSE_BASE_URL"]


def have_keys():
    return all(os.environ.get(k) for k in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_BASE_URL"))


def make_trace_id(seed, client=None):
    """Langfuse.create_trace_id(seed=...) (sha256(seed)[:16] hex); same formula if the SDK is absent."""
    try:
        fn = client.create_trace_id if client is not None else __import__("langfuse").Langfuse.create_trace_id
        return fn(seed=seed)
    except Exception:
        return hashlib.sha256(seed.encode("utf-8")).digest()[:16].hex()


# ---------- plan: everything that would be sent, built from files only ----------

def obs_text(obs):
    content = obs.get("content") if isinstance(obs, dict) else obs
    if content is None:
        return ""
    return content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, default=str)


def obs_failed(text):
    try:
        d = json.loads(text)
    except ValueError:
        return False
    return isinstance(d, dict) and (d.get("status") == "error" or d.get("exit_code") not in (None, 0))


def plan_steps(trace):
    """ATIF steps -> list of generations, each with its tool calls. System prompt is never copied."""
    steps = [s for s in (trace or {}).get("steps") or [] if isinstance(s, dict)]
    prev = next((s.get("message") for s in steps if s.get("source") == "user"), "")
    gens = []
    for s in steps:
        if s.get("source") != "agent":
            continue
        calls = [c for c in s.get("tool_calls") or [] if isinstance(c, dict)]
        otext = obs_text(s.get("observation"))
        msg = s.get("message") or ""
        if not msg and calls:
            msg = "tool_calls: " + ", ".join(str(c.get("function_name")) for c in calls)
        m = s.get("metrics") if isinstance(s.get("metrics"), dict) else {}
        usage = {k: int(m[src]) for k, src in (("input", "prompt_tokens"), ("output", "completion_tokens"),
                                                 ("input_cached_tokens", "cached_tokens")) if isinstance(m.get(src), int)}
        meta = {"step_id": s.get("step_id")}
        think = next((s[k] for k in THINK_KEYS if s.get(k)), None)
        if think:
            meta["thinking"] = cut(think if isinstance(think, str) else json.dumps(think, default=str), STEP_MAX)
        tools = []
        for i, c in enumerate(calls):
            out = otext if i == 0 else "(see first tool call of this step)"
            args = c.get("arguments")
            tools.append({"name": str(c.get("function_name") or "tool"),
                          "input": cut(json.dumps(args, ensure_ascii=False, default=str), STEP_MAX),
                          "output": cut(out, STEP_MAX), "error": obs_failed(otext)})
        gens.append({"model": s.get("model_name"), "input": cut(prev, STEP_MAX), "output": cut(msg, STEP_MAX),
                     "usage": usage, "metadata": meta, "tools": tools})
        prev = otext or msg
    return gens


def issue_texts(root):
    """id -> problem_statement. Gold patch / test_patch columns are never read into the result."""
    return {r.get("instance_id"): r.get("problem_statement") or ""
            for r in score.read_jsonl(Path(root) / "data" / "tasks.jsonl")}


def plan_run(rdir, version, tier, session, root, env, limit=None, client=None):
    rdir, root = Path(rdir), Path(root)
    base = rdir.resolve().name
    res = score.score_run(rdir, root)
    max_calls, max_min = score.read_caps(rdir)
    issues = issue_texts(root)
    rel = score.rel_to_root(rdir, root)
    tasks = res["tasks"][:limit] if limit else res["tasks"]
    plans = []
    for t in tasks:
        tid = t["id"]
        trace = score.read_json(rdir / "traces" / f"trace_{tid}.json", {}) or {}
        patch = score.read_text(rdir / "patches" / f"{tid}.patch")
        model = next((s.get("model_name") for s in trace.get("steps") or []
                      if isinstance(s, dict) and s.get("model_name")), None)
        tags = [version, tier, str(tid).split("_")[0], "resolved" if t["resolved"] else "failed"]
        if t["primary"]:
            tags.append(t["primary"])
        exhausted = t["tool_calls"] >= max_calls or t["dur"] >= 0.95 * max_min * 60
        scores = [("resolved", float(t["resolved"]), "BOOLEAN", None),
                  ("failure_tag", t["primary"] or "none", "CATEGORICAL", ",".join(t["tags"]) or "none"),
                  ("made_edit", float(t["patch"] > 0), "BOOLEAN", None),
                  ("budget_exhausted", float(exhausted), "BOOLEAN", None),
                  ("n_tool_calls", float(t["tool_calls"]), "NUMERIC", None),
                  ("minutes", round(t["minutes"], 2), "NUMERIC", None)]
        if t["cbe"] is not None:
            scores.append(("calls_before_edit", float(t["cbe"]), "NUMERIC", None))
        short = {"version": version, "tier": tier, "results_dir": rel, "model": model or "unknown",
                 "budget_calls": str(max_calls), "budget_min": str(max_min), "backend": BACKEND}
        log_tail = score.read_text(rdir / "test_outputs" / f"{tid}.log")[-LOG_TAIL:]
        plans.append({
            "id": tid, "name": f"solve-{tid}", "trace_id": make_trace_id(f"{version}:{tier}:{base}:{tid}", client),
            "session": session, "env": env, "tags": tags, "short_meta": short,
            "meta": dict(short, test_log_tail=log_tail, tags_all=t["tags"]),
            "input": cut(issues.get(tid, ""), ISSUE_MAX), "output": cut(patch, PATCH_MAX) or "(no patch)",
            "gens": plan_steps(trace), "scores": scores, "resolved": t["resolved"], "primary": t["primary"]})
    summary = {"passed": res["passed"], "n": res["n"], "mean_min": res["mean_min"], "fail_tags": res["fail_tags"],
               "version": version, "tier": tier, "results_dir": rel}
    if limit:
        summary["limit"] = limit
    sname = f"run-summary-{version}-{tier}"
    rate = res["passed"] / res["n"] if res["n"] else 0.0
    plans.append({"id": sname, "name": sname, "trace_id": make_trace_id(f"{version}:{tier}:{base}:run-summary", client),
                  "session": session, "env": env, "tags": [version, tier, "run-summary"], "short_meta": {"version": version, "tier": tier},
                  "meta": summary, "input": f"{version} {tier} {rel}", "gens": [], "resolved": None, "primary": None,
                  "output": f"passed {res['passed']}/{res['n']} fail_tags {json.dumps(res['fail_tags'])}",
                  "scores": [("pass_rate", round(rate, 4), "NUMERIC", f"{res['passed']}/{res['n']}")]})
    return plans


# ---------- sending ----------

def default_propagate(**kw):
    from langfuse import propagate_attributes
    return propagate_attributes(**kw)


def send(client, propagate, p):
    """Send one planned trace; return its URL."""
    with propagate(session_id=p["session"], tags=p["tags"], trace_name=p["name"], version=p["short_meta"]["version"],
                   metadata={k: cut(v, 200) for k, v in p["short_meta"].items()}, environment=p["env"]):
        root = client.start_observation(name=p["name"], as_type="agent" if p["gens"] else "span", input=p["input"],
                                        metadata=p["meta"], trace_context={"trace_id": p["trace_id"]})
        for g in p["gens"]:
            gen = root.start_observation(name="llm-turn", as_type="generation", model=g["model"], input=g["input"],
                                         output=g["output"], usage_details=g["usage"] or None, metadata=g["metadata"])
            for t in g["tools"]:
                tool = gen.start_observation(name=t["name"], as_type="tool", input=t["input"], output=t["output"],
                                             level="ERROR" if t["error"] else "DEFAULT")
                tool.end()
            gen.end()
        root.update(output=p["output"])
        root.end()
    for name, value, dtype, comment in p["scores"]:
        root.score_trace(name=name, value=value, data_type=dtype, comment=comment, score_id=f"{p['trace_id']}-{name}")
    return client.get_trace_url(trace_id=p["trace_id"])


def describe(p):
    n_tools = sum(len(g["tools"]) for g in p["gens"])
    sc = " ".join(f"{n}={v}" for n, v, _d, _c in p["scores"])
    return (f"{p['name']} id={p['trace_id']} tags={','.join(p['tags'])} session={p['session']} env={p['env']}\n"
            f"    generations={len(p['gens'])} tools={n_tools} input={len(p['input'])}ch output={len(p['output'])}ch\n"
            f"    scores: {sc}")


def upload(results_dir, version, tier, session=None, env="autoresearch", root=None, limit=None, dry_run=False,
           client=None, propagate=None, out=None):
    """Plan and (unless dry_run) send a run. Returns (n_ok, n_attempted)."""
    out = out or sys.stdout
    root = Path(root) if root else score.default_root()
    session = session or f"{version}-{tier}-{Path(results_dir).resolve().name}"
    plans = plan_run(results_dir, version, tier, session, root, env, limit, None if dry_run else client)
    if dry_run:
        print(f"DRY RUN: nothing sent. {len(plans)} traces ({len(plans) - 1} tasks + 1 summary)", file=out)
        for p in plans:
            print(describe(p), file=out)
        return len(plans), len(plans)
    propagate = propagate or default_propagate
    ok = 0
    for p in plans:
        try:
            url = send(client, propagate, p)
        except Exception as e:  # one bad task must not stop the others
            print(f"warning: {p['id']} upload failed: {type(e).__name__}: {e}", file=sys.stderr)
            continue
        ok += 1
        if p["resolved"] is not None:
            print(f"{p['id']} {'resolved' if p['resolved'] else 'FAILED'} {p['primary'] or 'none'} {url or '-'}", file=out)
        else:
            print(f"{p['name']} {url or '-'}", file=out)
    client.flush()
    print(f"uploaded {ok} traces", file=out)
    return ok, len(plans)


def main(argv=None, client=None, propagate=None):
    ap = argparse.ArgumentParser(description="Upload a tier run to Langfuse.")
    ap.add_argument("results_dir")
    ap.add_argument("--version", required=True)
    ap.add_argument("--tier", required=True)
    ap.add_argument("--session")
    ap.add_argument("--env", default="autoresearch")
    ap.add_argument("--root")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    root = Path(a.root) if a.root else score.default_root()
    kw = dict(session=a.session, env=a.env, root=root, limit=a.limit, propagate=propagate)
    if a.dry_run:
        upload(a.results_dir, a.version, a.tier, dry_run=True, **kw)
        return 0
    if client is None:
        load_env(root)
        if not have_keys():
            print(NO_KEYS_MSG, file=sys.stderr)
            return 0
        from langfuse import Langfuse
        client = Langfuse(environment=a.env)
        try:
            if not client.auth_check():
                raise RuntimeError("auth_check false")
        except Exception as e:
            print(f"langfuse: auth check failed ({type(e).__name__}), nothing uploaded", file=sys.stderr)
            return 1
    ok, attempted = upload(a.results_dir, a.version, a.tier, client=client, **kw)
    return 1 if attempted and not ok else 0


if __name__ == "__main__":
    sys.exit(main())
