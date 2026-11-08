#!/usr/bin/env python3
"""Send one eval run (results/kaggle_eval/<run>/tasks/*) to Langfuse: 1 trace per task, 1 child per LLM turn / tool call.
usage: .venv/bin/python research/agent_eval/observe/upload_run.py <run_dir> [max_tasks]
Scores per trace: resolved (hidden tests), made_edit, tool_error_rate, n_tool_calls, edit_before_call_8."""
import ast, json, os, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
for line in (ROOT / ".env").read_text().splitlines():
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1); os.environ.setdefault(k.strip(), v.strip().strip("\"'"))
from langfuse import Langfuse, propagate_attributes
run = Path(sys.argv[1]); limit = int(sys.argv[2]) if len(sys.argv) > 2 else 999
model = "e4b" if "e4b" in run.name else "31b"
lf = Langfuse(environment="development"); assert lf.auth_check()

def calls_of(m):
    tc = m.get("tool_calls")
    if isinstance(tc, str):
        try: tc = ast.literal_eval(tc)
        except Exception: tc = []
    return tc or []

for tdir in sorted((run / "tasks").iterdir())[:limit]:
    if not (tdir / "trace.json").exists(): continue
    msgs = json.load(open(tdir / "trace.json"))
    grade = (tdir / "grade.txt").read_text() if (tdir / "grade.txt").exists() else ""
    patch = (tdir / "patch.diff").read_text() if (tdir / "patch.diff").exists() else ""
    passed = "PASS" in grade.splitlines()[0] if grade else False
    issue = next((m["content"] for m in msgs if m["role"] == "user"), "")
    results = {m.get("tool_call_id"): m for m in msgs if m["role"] == "tool"}
    n_calls = n_err = first_edit = 0
    with propagate_attributes(session_id=run.name, tags=[model, run.name.split("_")[1] if "_" in run.name else run.name, tdir.name],
                              trace_name=f"solve-{tdir.name}"):
        root = lf.start_observation(name=f"solve-{tdir.name}", as_type="agent", input=issue[:8000], metadata={"run": run.name})
        for i, m in enumerate(msgs):
            if m["role"] != "assistant": continue
            g = root.start_observation(name=f"llm-turn-{i}", as_type="generation", model=f"gemma-{model}",
                                       input=msgs[i - 1]["content"][:4000] if i else "", output=(m.get("content") or "")[:4000])
            for c in calls_of(m):
                f = c.get("function", {}); n_calls += 1
                res = results.get(c.get("id"), {}).get("content", "")
                err = '"status": "error"' in res or '"exit_code": 1' in res or '"exit_code": 2' in res
                n_err += err
                if f.get("name") in ("edit_file", "write_file") and not err and not first_edit: first_edit = n_calls
                t = g.start_observation(name=f.get("name", "tool"), as_type="tool", input=f.get("arguments", "")[:4000],
                                        output=res[:4000], level="ERROR" if err else "DEFAULT")
                t.end()
            g.end()
        root.update(output=patch[:8000] or "(no patch)").end()
        for n, v, dt in [("resolved", float(passed), "BOOLEAN"), ("made_edit", float(bool(patch.strip())), "BOOLEAN"),
                         ("tool_error_rate", n_err / max(n_calls, 1), "NUMERIC"), ("n_tool_calls", float(n_calls), "NUMERIC"),
                         ("edit_before_call_8", float(0 < first_edit <= 8), "BOOLEAN")]:
            root.score_trace(name=n, value=v, data_type=dt)
        print(tdir.name, "pass" if passed else "FAIL", f"calls={n_calls} err={n_err}", lf.get_trace_url(trace_id=root.trace_id))
lf.flush()
