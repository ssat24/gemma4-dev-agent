#!/usr/bin/env python3
"""Show every step of an ATIF trace: full terminal print and/or a standalone HTML page.

Usage:
  scripts/view_trace.py results/<task>/<run>            # terminal, everything, no truncation
  scripts/view_trace.py results/<task>/<run> --html     # also write <run>/trace.html
  scripts/view_trace.py <trace.json> --html --open --quiet
"""
import argparse, html, json, subprocess, sys
from pathlib import Path

RESET, DIM, BOLD = "\033[0m", "\033[2m", "\033[1m"
COLORS = ["\033[36m", "\033[33m", "\033[35m", "\033[32m", "\033[34m", "\033[31m"]


def find_trace(p: Path) -> Path:
    if p.is_file():
        return p
    hits = sorted((p / "traces").glob("trace_*.json")) or sorted(p.glob("trace_*.json"))
    if not hits:
        sys.exit(f"no trace_*.json under {p}")
    return hits[0]


def unwrap(v):
    """observation/tool results are often {'content': '<json string>'}; make them readable."""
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
    if isinstance(v, dict):  # unescape long stdout/content/diff fields so they read as text
        parts = []
        for k, x in v.items():
            if isinstance(x, str) and ("\n" in x or len(x) > 80):
                parts.append(f"{k}:\n{x}")
            else:
                parts.append(f"{k}: {json.dumps(x, ensure_ascii=False)}")
        return "\n".join(parts)
    return v if isinstance(v, str) else json.dumps(v, indent=2, ensure_ascii=False)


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
            "pt": m.get("prompt_tokens", 0), "ct": m.get("completion_tokens", 0),
            "cached": m.get("cached_tokens", 0),
        })
        prev = el
    return out


def terminal(trace, steps):
    authors = list(dict.fromkeys(s["author"] for s in steps))
    col = {a: COLORS[i % len(COLORS)] for i, a in enumerate(authors)}
    fm = trace.get("final_metrics", {})
    print(f"{BOLD}{len(steps)} steps  {steps[-1]['t']:.1f}s  prompt={fm.get('total_prompt_tokens')} "
          f"completion={fm.get('total_completion_tokens')} cached={fm.get('total_cached_tokens')}{RESET}")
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


CSS = """
:root{--bg:#fff;--card:#f6f7f9;--ink:#15181d;--mut:#5b6472;--line:#dde1e7;--bar:#2a6fdb;--code:#eef0f4}
@media(prefers-color-scheme:dark){:root{--bg:#14161a;--card:#1c1f25;--ink:#e8eaee;--mut:#9aa3b0;--line:#2c313a;--bar:#6aa3ff;--code:#101216}}
body{margin:0;padding:24px;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,sans-serif;max-width:1000px;margin:auto}
h1{font-size:18px;margin:0 0 4px}.sub{color:var(--mut);margin-bottom:16px}
.tl{display:flex;height:22px;gap:2px;margin:8px 0 20px}.tl a{background:var(--bar);border-radius:3px;min-width:3px;opacity:.85}
.tl a:hover{opacity:1;outline:2px solid var(--ink)}
details{background:var(--card);border:1px solid var(--line);border-radius:8px;margin:8px 0;padding:0 12px}
summary{cursor:pointer;padding:10px 0;display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}
.who{font-weight:600}.meta{color:var(--mut);font-size:12px}.tag{border:1px solid var(--line);border-radius:10px;padding:0 8px;font-size:12px}
pre{background:var(--code);border:1px solid var(--line);border-radius:6px;padding:10px;overflow:auto;white-space:pre-wrap;word-break:break-word;font:12px/1.45 ui-monospace,Menlo,monospace}
.lbl{color:var(--mut);font-size:12px;margin:10px 0 2px;text-transform:uppercase;letter-spacing:.04em}
.diff-add{color:#1a7f37}.diff-del{color:#cf222e}
@media(prefers-color-scheme:dark){.diff-add{color:#56d364}.diff-del{color:#ff7b72}}
"""


def block(label, text):
    t = html.escape(text)
    if "\n+++ " in text or text.startswith("diff --git"):
        t = "\n".join(
            f'<span class="diff-add">{l}</span>' if l.startswith("+") and not l.startswith("+++")
            else f'<span class="diff-del">{l}</span>' if l.startswith("-") and not l.startswith("---") else l
            for l in t.split("\n"))
    return f'<div class="lbl">{html.escape(label)}</div><pre>{t}</pre>'


def page(trace, steps, title):
    fm = trace.get("final_metrics", {})
    total = steps[-1]["t"] or 1
    bars = "".join(
        f'<a href="#s{s["id"]}" style="flex:{max(s["dt"], .05)}" '
        f'title="step {s["id"]} [{html.escape(s["author"])}] {s["dt"]:.1f}s"></a>' for s in steps)
    cards = []
    for s in steps:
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
        cards.append(
            f'<details id="s{s["id"]}"><summary><span class="who">#{s["id"]} {html.escape(s["author"])}</span>'
            f'<span class="tag">{html.escape(s["event"] or s["source"])}</span>'
            f'<span>{html.escape(first)}</span>'
            f'<span class="meta">+{s["dt"]:.1f}s · {s["pt"]}→{s["ct"]} tok</span></summary>{body}</details>')
    return (f'<!doctype html><meta charset="utf-8"><title>{html.escape(title)}</title><style>{CSS}</style>'
            f'<h1>{html.escape(title)}</h1><div class="sub">{len(steps)} steps · {total:.1f}s · '
            f'prompt {fm.get("total_prompt_tokens")} · completion {fm.get("total_completion_tokens")} · '
            f'cached {fm.get("total_cached_tokens")}</div>'
            f'<div class="tl" role="img" aria-label="time per step">{bars}</div>{"".join(cards)}'
            '<script>document.querySelectorAll("details").forEach(d=>{});'
            'if(location.hash){const e=document.querySelector(location.hash);e&&(e.open=true)}'
            'addEventListener("hashchange",()=>{const e=document.querySelector(location.hash);e&&(e.open=true)})</script>')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("path", type=Path)
    ap.add_argument("--html", action="store_true", help="write trace.html next to the trace")
    ap.add_argument("--open", action="store_true", help="open the HTML in a browser")
    ap.add_argument("--quiet", action="store_true", help="skip terminal print")
    a = ap.parse_args()
    tp = find_trace(a.path)
    trace = json.loads(tp.read_text())
    steps = steps_of(trace)
    if not a.quiet:
        terminal(trace, steps)
    if a.html or a.open:
        out = tp.parent.parent / "trace.html" if tp.parent.name == "traces" else tp.with_suffix(".html")
        out.write_text(page(trace, steps, f"{tp.stem} ({tp.parent.parent.name})"))
        print(f"\nHTML: {out}")
        if a.open:
            subprocess.run(["open", str(out)])


if __name__ == "__main__":
    main()
