#!/usr/bin/env python3
"""Debug view of one eval run: every parameter, every LLM call (full input/output), steps, outcome.

Usage:
  scripts/view_trace.py results/<task>/<run>               # terminal, everything, nothing truncated
  scripts/view_trace.py results/<task>/<run> --html --open # also write <run>/trace.html and open it
  scripts/view_trace.py results/<task>/<run> --html --quiet

Reads (all optional except the trace): traces/trace_*.json, llm_calls.jsonl (exact requests/responses via
scripts/llm_log_proxy.py), run_meta.json + submission/ (saved by run_local_eval.sh), task_results.jsonl,
patches/*.patch, test_outputs/*.log.
"""
import argparse, html, json, re, subprocess, sys
from pathlib import Path

RESET, DIM, BOLD = "\033[0m", "\033[2m", "\033[1m"
COLORS = ["\033[36m", "\033[33m", "\033[35m", "\033[32m", "\033[34m", "\033[31m"]
ANSI = re.compile(r"\x1b\[[0-9;]*m")


# ---------------------------------------------------------------- loading
def find_run(p: Path):
    if p.is_file():
        return p, p.parent.parent
    hits = sorted((p / "traces").glob("trace_*.json")) or sorted(p.glob("trace_*.json"))
    if not hits:
        sys.exit(f"no trace_*.json under {p}")
    return hits[0], p


def read(path: Path, default=""):
    return path.read_text(errors="replace") if path.exists() else default


def jl(path: Path):
    return [json.loads(l) for l in read(path).splitlines() if l.strip()]


def unwrap(v):
    if isinstance(v, dict) and set(v) <= {"content", "extra"} and "content" in v:
        v = v["content"]
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


def pretty(v) -> str:
    v = unwrap(v)
    if isinstance(v, dict):
        out = []
        for k, x in v.items():
            if isinstance(x, str) and ("\n" in x or len(x) > 80):
                out.append(f"{k}:\n{x}")
            else:
                out.append(f"{k}: {json.dumps(x, ensure_ascii=False)}")
        return "\n".join(out)
    return v if isinstance(v, str) else json.dumps(v, indent=2, ensure_ascii=False)


def mtext(m: dict) -> str:
    c = m.get("content")
    if isinstance(c, list):
        c = "\n".join(x.get("text", json.dumps(x)) if isinstance(x, dict) else str(x) for x in c)
    out = c or ""
    for tc in m.get("tool_calls") or []:
        f = tc.get("function") or {}
        out += f"\n→ {f.get('name')}({f.get('arguments')})"
    if m.get("tool_call_id"):
        out = f"[result of {m['tool_call_id']}]\n" + out
    return out


def resp_parts(rec: dict):
    r = rec.get("response") or {}
    if not r.get("choices"):
        return {"content": json.dumps(r, ensure_ascii=False), "reasoning": "", "calls": [], "usage": {}, "finish": ""}
    ch = r["choices"][0]
    m = ch.get("message") or {}
    calls = [((tc.get("function") or {}).get("name"), (tc.get("function") or {}).get("arguments"))
             for tc in m.get("tool_calls") or []]
    return {"content": m.get("content") or "", "reasoning": m.get("reasoning") or m.get("reasoning_content") or "",
            "calls": calls, "usage": r.get("usage") or {}, "finish": ch.get("finish_reason") or ""}


def short_agent(a: str) -> str:
    m = re.search(r"You are the ([A-Z_ ]+)", a)
    if m:
        return m.group(1).strip().lower().replace(" ", "_")
    return "editor" if a.startswith("You fix") else a[:24]


def annotate_calls(recs):
    """Label each call with its agent (first line of its system prompt) and which messages are new vs the
    same agent's previous call. Nothing is dropped: every call keeps its COMPLETE message list."""
    last, out = {}, []
    t0 = recs[0]["t_start"] if recs else 0
    for r in recs:
        msgs = (r.get("request") or {}).get("messages") or []
        sysm = next((mtext(m) for m in msgs if m.get("role") == "system"), "")
        agent = sysm.strip().split("\n")[0][:60] or "(no system prompt)"
        prev, k = last.get(agent, []), 0
        while k < len(prev) and k < len(msgs) and prev[k] == msgs[k]:
            k += 1
        out.append({"rec": r, "agent": agent, "short": short_agent(agent), "msgs": msgs, "new_from": k,
                    "t0": r["t_start"] - t0, "t1": r["t_end"] - t0})
        last[agent] = msgs
    return out


def steps_of(trace: dict):
    prev, out = 0.0, []
    for s in trace["steps"]:
        ex = s.get("extra") or {}
        el = float(ex.get("elapsed_s", prev))
        m = s.get("metrics") or {}
        out.append({
            "id": s["step_id"], "source": s["source"], "author": ex.get("author") or s["source"],
            "event": ex.get("event_type", ""), "t": el, "dt": max(el - prev, 0.0),
            "msg": s.get("message") or "", "reasoning": s.get("reasoning_content") or "",
            "calls": s.get("tool_calls") or [], "obs": s.get("observation"),
            "pt": m.get("prompt_tokens", 0), "ct": m.get("completion_tokens", 0), "cached": m.get("cached_tokens", 0),
        })
        prev = el
    return out


def load_run(trace_path: Path, run: Path):
    trace = json.loads(trace_path.read_text())
    sub = {}
    if (run / "submission").is_dir():
        for f in sorted((run / "submission").rglob("*")):
            if f.is_file() and f.suffix in {".yaml", ".yml", ".md", ".txt", ".py"}:
                sub[str(f.relative_to(run / "submission"))] = read(f)
    results = jl(run / "task_results.jsonl")
    patches = sorted((run / "patches").glob("*.patch"))
    tests = sorted((run / "test_outputs").glob("*.log"))
    return {
        "trace": trace, "steps": steps_of(trace), "calls": annotate_calls(jl(run / "llm_calls.jsonl")), "run": run,
        "meta": json.loads(read(run / "run_meta.json", "{}")), "sub": sub,
        "result": results[0] if results else {}, "patch": read(patches[0]) if patches else "",
        "tests": ANSI.sub("", read(tests[0])) if tests else "",
    }


# ---------------------------------------------------------------- parameters
def per_agent(calls):
    agents = {}
    for c in calls:
        a = agents.setdefault(c["short"], {"n": 0, "lat": 0.0, "pt": 0, "ct": 0, "req": {}, "tools": []})
        r, u = c["rec"], resp_parts(c["rec"])["usage"]
        a["n"] += 1
        a["lat"] += r["latency_s"]
        a["pt"] += u.get("prompt_tokens", 0) or 0
        a["ct"] += u.get("completion_tokens", 0) or 0
        req = r.get("request") or {}
        a["req"] = {k: v for k, v in req.items() if k not in ("messages", "tools")}
        a["tools"] = [(t.get("function") or {}).get("name") for t in req.get("tools") or []]
    return agents


def yaml_get(text: str, key: str):
    m = re.search(rf"^\s*{key}:\s*(.+)$", text, re.M)
    return m.group(1).strip() if m else "-"


def param_sections(d):
    """[(title, [(key, value)])] - every parameter that shaped this run."""
    meta, res, calls = d["meta"], d["result"], d["calls"]
    dirty = meta.get("git_dirty_files") or []
    git = f"{meta.get('git_branch', '?')} @ {meta.get('git_commit', '?')}" + (
        f"  (uncommitted in submission/: {', '.join(dirty)})" if dirty else "")
    if res:
        verdict = "✓ RESOLVED" if res.get("resolved") else "✗ NOT RESOLVED"
    else:
        verdict = "?"
    secs = [("Run", [
        ("task", res.get("instance_id") or meta.get("task", "?")), ("repo", res.get("repo", "?")),
        ("run name", meta.get("run", d["run"].name)), ("started", meta.get("started", "?")), ("git", git),
        ("backend models file", meta.get("models_yaml", "?")), ("RESULT", verdict),
        ("duration_seconds", res.get("duration_seconds", "?")), ("test_exit_code", res.get("test_exit_code", "?")),
        ("agent_patch_size (bytes)", res.get("agent_patch_size", "?")), ("tool_calls used", res.get("tool_calls", "?")),
        ("total_llm_calls", res.get("total_llm_calls", "?")), ("error", res.get("error"))])]
    ev = d["sub"].get("eval_config.yaml")
    if ev:
        secs.append(("Budgets (submission/eval_config.yaml)", [
            (m.group(1), m.group(2)) for l in ev.splitlines() if (m := re.match(r"\s+(\w+):\s*(.+)", l))]))
    if meta.get("models_yaml_text"):
        secs.append(("Model backend (configs/*.yaml, api_key removed)", [("", meta["models_yaml_text"])]))
    cfg = d["sub"].get("configs/sampling.yaml") or d["sub"].get("sub_agents/sampling.yaml") or ""
    sent = per_agent(calls)
    anyreq = next(iter(sent.values()))["req"] if sent else {}
    if cfg:
        tb_sent = any("thinking_budget" in json.dumps(v["req"]) for v in sent.values())
        secs.append(("Configured (YAML) vs actually sent (HTTP request)", [
            ("sampling.yaml", cfg.strip()),
            ("thinking_budget: YAML → request", yaml_get(cfg, "thinking_budget") + " → " + (
                "sent" if tb_sent else "NOT sent; request has only chat_template_kwargs=" + json.dumps(anyreq.get("chat_template_kwargs")))),
            ("max_output_tokens (YAML) → max_completion_tokens (request)",
             f"{yaml_get(cfg, 'max_output_tokens')} → {anyreq.get('max_completion_tokens', '-')}"),
            ("temperature / top_p: YAML → request",
             f"{yaml_get(cfg, 'temperature')} / {yaml_get(cfg, 'top_p')} → {anyreq.get('temperature', '-')} / {anyreq.get('top_p', '-')}")]))
    if "agent.yaml" in d["sub"]:
        secs.append(("Flow (submission/agent.yaml)", [("", d["sub"]["agent.yaml"].strip())]))
    return secs


def agent_table(calls):
    rows = []
    for name, a in per_agent(calls).items():
        r = a["req"]
        rows.append([name, a["n"], f"{a['lat']:.1f}s", f"{a['pt']}→{a['ct']}", r.get("model"), r.get("temperature"),
                     r.get("top_p"), r.get("max_completion_tokens"), json.dumps(r.get("chat_template_kwargs")),
                     ", ".join(t for t in a["tools"] if t) or "(none)"])
    return ["agent", "LLM calls", "LLM time", "tokens in→out", "model", "temperature", "top_p", "max_completion_tokens",
            "chat_template_kwargs", "tools offered"], rows


# ---------------------------------------------------------------- terminal
def terminal(d):
    calls, steps = d["calls"], d["steps"]
    print(f"{BOLD}=== PARAMETERS ==={RESET}")
    for title, rows in param_sections(d):
        print(f"\n{BOLD}{title}{RESET}")
        for k, v in rows:
            print(f"  {k}: {v}" if k else "  " + str(v).replace("\n", "\n  "))
    if calls:
        h, rows = agent_table(calls)
        print(f"\n{BOLD}Per-agent LLM request parameters (as sent){RESET}")
        for r in rows:
            print("  " + " | ".join(f"{k}={v}" for k, v in zip(h, r)))
        print(f"\n{BOLD}=== {len(calls)} LLM CALLS (exact requests/responses) ==={RESET}")
    for c in calls:
        r, p = c["rec"], resp_parts(c["rec"])
        u = p["usage"]
        print(f"\n{BOLD}━━ call {r['i']}  [{c['short']}]  t={c['t0']:.1f}s→{c['t1']:.1f}s  {r['latency_s']}s  http {r['status']}  "
              f"tok {u.get('prompt_tokens', '?')}→{u.get('completion_tokens', '?')}  finish={p['finish']}{RESET}")
        extra = {k: v for k, v in r["request"].items() if k not in ("messages", "tools")}
        print(f"{DIM}request params: {json.dumps(extra)}{RESET}")
        for i, m in enumerate(c["msgs"]):
            tag = "NEW" if i >= c["new_from"] else "old"
            print(f"{BOLD}INPUT {i} {tag} [{m.get('role')}]:{RESET}\n{mtext(m)}")
        if p["reasoning"]:
            print(f"{DIM}OUTPUT thinking:\n{p['reasoning']}{RESET}")
        if p["content"]:
            print(f"{BOLD}OUTPUT:{RESET}\n{p['content']}")
        for n, a in p["calls"]:
            print(f"{BOLD}OUTPUT tool call → {n}{RESET}\n{a}")
    authors = list(dict.fromkeys(s["author"] for s in steps))
    col = {a: COLORS[i % len(COLORS)] for i, a in enumerate(authors)}
    print(f"\n{BOLD}=== TRACE STEPS ({len(steps)} steps, {steps[-1]['t']:.1f}s) ==={RESET}")
    for s in steps:
        c = col[s["author"]]
        print(f"\n{c}{BOLD}━━ step {s['id']}  [{s['author']}]  +{s['dt']:.1f}s @ {s['t']:.1f}s  "
              f"tok {s['pt']}→{s['ct']} (cached {s['cached']}){RESET}")
        if s["reasoning"]:
            print(f"{DIM}thinking:\n{s['reasoning']}{RESET}")
        if s["msg"]:
            print(f"{c}{s['source']}:{RESET}\n{s['msg']}")
        for tc in s["calls"]:
            print(f"{c}→ {tc.get('function_name')}{RESET}\n{pretty(tc.get('arguments'))}")
        if s["obs"] is not None:
            print(f"{DIM}← result:{RESET}\n{pretty(s['obs'])}")
    if d["patch"]:
        print(f"\n{BOLD}=== FINAL PATCH ==={RESET}\n{d['patch']}")
    if d["tests"]:
        print(f"\n{BOLD}=== TEST OUTPUT ==={RESET}\n{d['tests']}")


# ---------------------------------------------------------------- html
CSS = """
:root{--bg:#fff;--card:#f6f7f9;--ink:#15181d;--mut:#5b6472;--line:#dde1e7;--bar:#2a6fdb;--code:#eef0f4;--ok:#1a7f37;--bad:#cf222e;--new:#fff4c2}
@media(prefers-color-scheme:dark){:root{--bg:#14161a;--card:#1c1f25;--ink:#e8eaee;--mut:#9aa3b0;--line:#2c313a;--bar:#6aa3ff;--code:#101216;--ok:#56d364;--bad:#ff7b72;--new:#4a3f10}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,sans-serif}
main{max-width:1180px;margin:auto;padding:0 24px 60px}
nav{position:sticky;top:0;z-index:5;background:var(--bg);border-bottom:1px solid var(--line);padding:8px 24px;display:flex;gap:12px;align-items:center;flex-wrap:wrap}
nav a{color:var(--ink)}nav input{flex:1;min-width:160px;padding:4px 8px;border:1px solid var(--line);border-radius:6px;background:var(--card);color:var(--ink)}
nav button{border:1px solid var(--line);background:var(--card);color:var(--ink);border-radius:6px;padding:3px 10px;cursor:pointer}
h1{font-size:18px;margin:26px 0 8px;scroll-margin-top:50px}h2{font-size:12px;margin:14px 0 4px;color:var(--mut);text-transform:uppercase;letter-spacing:.04em}
.badge{display:inline-block;border:1px solid var(--line);border-radius:10px;padding:0 9px;font-size:12px;margin-right:4px}
.ok{color:var(--ok);font-weight:600}.bad{color:var(--bad);font-weight:600}
table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid var(--line);padding:4px 8px;text-align:left;vertical-align:top}
th{color:var(--mut);font-weight:600}td.k{color:var(--mut);white-space:nowrap;width:1%}
details{background:var(--card);border:1px solid var(--line);border-radius:8px;margin:6px 0;padding:0 12px;scroll-margin-top:50px}
details details{background:transparent;margin:4px 0}
summary{cursor:pointer;padding:8px 0;display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}
.who{font-weight:600}.meta{color:var(--mut);font-size:12px}
pre{background:var(--code);border:1px solid var(--line);border-radius:6px;padding:10px;overflow:auto;max-height:520px;white-space:pre-wrap;word-break:break-word;font:12px/1.45 ui-monospace,Menlo,monospace;margin:4px 0 8px}
.newmsg>summary{background:var(--new);border-radius:4px;padding-left:6px}
.lane{display:flex;align-items:center;gap:8px;margin:3px 0}.lane b{width:110px;font-weight:500;font-size:12px;text-align:right;color:var(--mut)}
.track{position:relative;flex:1;height:20px;background:var(--card);border-radius:4px}
.track a{position:absolute;top:2px;height:16px;background:var(--bar);border-radius:3px;min-width:3px;opacity:.9}.track a:hover{outline:2px solid var(--ink)}
.axis{display:flex;justify-content:space-between;margin-left:118px;color:var(--mut);font-size:11px}
.add{color:var(--ok)}.del{color:var(--bad)}.cp{float:right;font-size:11px;cursor:pointer;color:var(--mut)}
.hide{display:none}
"""

JS = """
const $=s=>document.querySelectorAll(s);
function setAll(o){$('main details').forEach(d=>d.open=o)}
function openHash(){if(location.hash){const e=document.querySelector(location.hash);if(e){let p=e;while(p){if(p.tagName=='DETAILS')p.open=true;p=p.parentElement}e.scrollIntoView()}}}
addEventListener('hashchange',openHash);openHash();
document.getElementById('q').addEventListener('input',e=>{const q=e.target.value.toLowerCase();
 $('details.call,details.step').forEach(d=>{const hit=!q||d.textContent.toLowerCase().includes(q);d.classList.toggle('hide',!hit);if(q&&hit)d.open=true})});
function cp(b){navigator.clipboard.writeText(b.parentElement.nextElementSibling.innerText);b.textContent='copied';setTimeout(()=>b.textContent='copy',900)}
"""


def esc(x):
    return html.escape(str(x))


def block(label, text):
    t = esc(text)
    if "\n+++ " in text or text.startswith("diff --git"):
        t = "\n".join(
            f'<span class="add">{l}</span>' if l.startswith("+") and not l.startswith("+++")
            else f'<span class="del">{l}</span>' if l.startswith("-") and not l.startswith("---") else l
            for l in t.split("\n"))
    return (f'<div class="meta"><span class="cp" onclick="cp(this)">copy</span>{esc(label)} · {len(text)} chars</div>'
            f'<pre>{t}</pre>')


def params_html(d):
    out = ""
    for title, rows in param_sections(d):
        out += f"<h2>{esc(title)}</h2><table>"
        for k, v in rows:
            if k == "":
                out += f'<tr><td colspan="2"><pre>{esc(v)}</pre></td></tr>'
            else:
                sv = str(v)
                cls = ' class="ok"' if sv.startswith("✓") else ' class="bad"' if "✗" in sv or "NOT sent" in sv else ""
                out += f'<tr><td class="k">{esc(k)}</td><td{cls}>{esc(v)}</td></tr>'
        out += "</table>"
    if d["calls"]:
        h, rows = agent_table(d["calls"])
        out += "<h2>Per-agent LLM request parameters (as actually sent)</h2><table><tr>"
        out += "".join(f"<th>{esc(x)}</th>" for x in h) + "</tr>"
        out += "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in rows) + "</table>"
    if d["sub"]:
        out += "<h2>Submission files used (exact copy)</h2>"
        for name, text in d["sub"].items():
            out += (f'<details><summary class="who">{esc(name)} <span class="meta">{len(text)} chars</span></summary>'
                    f'{block(name, text)}</details>')
    return out


def timeline_html(calls):
    if not calls:
        return ""
    total = max(c["t1"] for c in calls) or 1
    out = "<h1 id=timeline>Timeline (LLM calls; gaps = tool execution)</h1>"
    for ln in dict.fromkeys(c["short"] for c in calls):
        bars = "".join(
            f'<a href="#call{c["rec"]["i"]}" title="call {c["rec"]["i"]} · {c["rec"]["latency_s"]}s" '
            f'style="left:{c["t0"] / total * 100:.2f}%;width:{max((c["t1"] - c["t0"]) / total * 100, .4):.2f}%"></a>'
            for c in calls if c["short"] == ln)
        out += f'<div class="lane"><b>{esc(ln)}</b><div class="track">{bars}</div></div>'
    return out + '<div class="axis">' + "".join(f"<span>{total * i / 5:.0f}s</span>" for i in range(6)) + "</div>"


def call_html(c, n):
    r, p = c["rec"], resp_parts(c["rec"])
    u, i = p["usage"], r["i"]
    kinds = ", ".join(a for a, _ in p["calls"]) or (p["content"].strip().split("\n")[0][:90] if p["content"] else "(empty)")
    extra = {k: v for k, v in r["request"].items() if k not in ("messages", "tools")}
    body = block("request parameters", json.dumps(extra, indent=1))
    tools = r["request"].get("tools") or []
    if tools:
        names = ", ".join((t.get("function") or {}).get("name", "?") for t in tools)
        body += (f'<details><summary>tools offered ({len(tools)}): {esc(names)}</summary>'
                 f'{block("tool schemas", json.dumps(tools, indent=1))}</details>')
    body += "<h2>Input messages (complete)</h2>"
    for k, m in enumerate(c["msgs"]):
        role = m.get("role")
        new = k >= c["new_from"] and role != "system"
        op = " open" if new or (role == "system" and i == 1) else ""
        label = f"message {k} ({role})"
        note = " · NEW since this agent's previous call" if new else ""
        body += (f'<details class="{"newmsg" if new else ""}"{op}><summary><span class="who">[{k}] {esc(role)}</span>'
                 f'<span class="meta">{len(mtext(m))} chars{esc(note)}</span></summary>{block(label, mtext(m))}</details>')
    body += "<h2>Output</h2>"
    if p["reasoning"]:
        body += f'<details><summary>thinking</summary>{block("thinking", p["reasoning"])}</details>'
    if p["content"]:
        body += block("assistant text", p["content"])
    for nme, a in p["calls"]:
        body += block(f"tool call → {nme}", a or "")
    cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens", "?")
    body += (f'<div class="meta">finish_reason={esc(p["finish"])} · prompt {u.get("prompt_tokens", "?")} · '
             f'completion {u.get("completion_tokens", "?")} · cached {cached}</div>')
    body += ('<details><summary>raw request / response JSON</summary>'
             f'{block("request", json.dumps(r["request"], indent=1, ensure_ascii=False))}'
             f'{block("response", json.dumps(r["response"], indent=1, ensure_ascii=False))}</details>')
    prev = f'<a href="#call{i - 1}">← prev</a> ' if i > 1 else ""
    nxt = f'<a href="#call{i + 1}">next →</a>' if i < n else ""
    return (f'<details class="call" id="call{i}"><summary><span class="who">call {i} · {esc(c["short"])}</span>'
            f'<span class="badge">{r["latency_s"]}s</span>'
            f'<span class="badge">{u.get("prompt_tokens", "?")}→{u.get("completion_tokens", "?")} tok</span>'
            f'<span class="badge">http {r["status"]}</span><span>→ {esc(kinds)}</span></summary>{body}'
            f'<div class="meta">{prev}{nxt}</div></details>')


def step_html(s):
    body = ""
    if s["reasoning"]:
        body += block("thinking", s["reasoning"])
    if s["msg"]:
        body += block(f'{s["source"]} message', s["msg"])
    for tc in s["calls"]:
        body += block(f'call: {tc.get("function_name")}', pretty(tc.get("arguments")))
    if s["obs"] is not None:
        body += block("result", pretty(s["obs"]))
    first = (s["msg"] or (s["calls"] and s["calls"][0].get("function_name")) or "").split("\n")[0][:110]
    return (f'<details class="step" id="s{s["id"]}"><summary><span class="who">#{s["id"]} {esc(s["author"])}</span>'
            f'<span class="badge">{esc(s["event"] or s["source"])}</span><span>{esc(first)}</span>'
            f'<span class="meta">+{s["dt"]:.1f}s · {s["pt"]}→{s["ct"]} tok</span></summary>{body}</details>')


def page(d, title):
    res, calls = d["result"], d["calls"]
    ok = res.get("resolved")
    head = (f'<span class="{"ok" if ok else "bad"}">{"✓ resolved" if ok else "✗ not resolved"}</span> '
            f'<span class="badge">{res.get("duration_seconds", "?")}s</span><span class="badge">{len(calls)} LLM calls</span>'
            f'<span class="badge">{res.get("tool_calls", "?")} tool calls</span>'
            f'<span class="badge">patch {res.get("agent_patch_size", "?")} B</span>')
    outcome = ""
    if d["patch"]:
        outcome += f'<details open><summary class="who">Final patch</summary>{block("patch", d["patch"])}</details>'
    if d["tests"]:
        outcome += f'<details open><summary class="who">Test output</summary>{block("pytest", d["tests"])}</details>'
    calls_html = "".join(call_html(c, len(calls)) for c in calls) or (
        "<p>No llm_calls.jsonl for this run (older run, or LLM_LOG=0).</p>")
    return (f'<!doctype html><meta charset="utf-8"><title>{esc(title)}</title><style>{CSS}</style>'
            '<nav><b>debug</b><a href="#params">params</a><a href="#timeline">timeline</a><a href="#calls">LLM calls</a>'
            '<a href="#steps">steps</a><a href="#outcome">outcome</a>'
            '<input id="q" placeholder="filter calls/steps by text…"><button onclick="setAll(true)">expand all</button>'
            '<button onclick="setAll(false)">collapse all</button></nav>'
            f'<main><h1 id=params>{esc(title)}</h1><div>{head}</div>{params_html(d)}{timeline_html(calls)}'
            f'<h1 id=calls>LLM calls: exact system prompt, inputs, outputs</h1>{calls_html}'
            f'<h1 id=steps>Trace steps (harness view)</h1>{"".join(step_html(s) for s in d["steps"])}'
            f'<h1 id=outcome>Outcome</h1>{outcome}</main><script>{JS}</script>')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("path", type=Path)
    ap.add_argument("--html", action="store_true", help="write trace.html in the run dir")
    ap.add_argument("--open", action="store_true", help="open the HTML in a browser")
    ap.add_argument("--quiet", action="store_true", help="skip terminal print")
    a = ap.parse_args()
    tp, run = find_run(a.path)
    d = load_run(tp, run)
    if not a.quiet:
        terminal(d)
    if a.html or a.open:
        out = run / "trace.html"
        out.write_text(page(d, f"{run.parent.name} / {run.name}"))
        print(f"\nHTML: {out}")
        if a.open:
            subprocess.run(["open", str(out)])


if __name__ == "__main__":
    main()
