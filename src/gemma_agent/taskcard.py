"""🃏 Task card viewer: issue, stats, colour-coded reference diff, optional agent patch."""

from pathlib import Path

from IPython.display import HTML, display

from . import display as ui


def render_diff(diff, max_lines=70):
    """Unified diff as HTML: green adds, red deletes, blue hunk headers."""
    out = []
    for i, line in enumerate((diff or "").splitlines()):
        if i >= max_lines:
            out.append('<span style="color:#5F6368">… truncated …</span>')
            break
        if line.startswith("+") and not line.startswith("+++"):
            style = "color:#137333;background:#E6F4EA"
        elif line.startswith("-") and not line.startswith("---"):
            style = "color:#C5221F;background:#FCE8E6"
        elif line.startswith("@@"):
            style = "color:#1A73E8;font-weight:600"
        elif line.startswith(("---", "+++", "diff ")):
            style = "color:#5F6368;font-weight:600"
        else:
            style = "color:#202124"
        out.append(f'<span style="{style}">{ui.esc(line) or "&nbsp;"}</span>')
    return ('<pre style="font-size:12px;line-height:1.4;background:#F8F9FA;padding:10px;border-radius:8px;'
            'overflow-x:auto;margin:0">' + "\n".join(out) + "</pre>")


def badge(text, color="#1A73E8"):
    """Small coloured pill."""
    return (f'<span style="background:{color};color:#fff;border-radius:10px;padding:2px 9px;margin-right:5px;'
            f'font-size:12px">{ui.esc(text)}</span>')


def find_agent_patch(instance_id, results_root):
    """Newest results/**/patches/<instance_id>.patch, or None."""
    hits = sorted(Path(results_root).glob(f"**/patches/{instance_id}.patch"), key=lambda p: p.stat().st_mtime)
    return hits[-1] if hits else None


def show_task(df, instance_id, max_problem_chars=1800, max_diff_lines=70, results_root=None):
    """Render one task card. df must come from patches.enrich(). results_root → also show latest agent patch."""
    r = df.loc[df["instance_id"] == instance_id]
    if r.empty:
        ui.callout(f"Unknown instance_id <code>{ui.esc(instance_id)}</code>", "err")
        return
    r = r.iloc[0]
    problem = r["problem_statement"]
    problem = problem[:max_problem_chars] + ("\n…" if len(problem) > max_problem_chars else "")
    flags = "".join(badge(k.replace("_", " "), "#34A853") for k in
                    ["mentions_file_path", "mentions_symbol", "has_traceback", "has_hints"] if bool(r.get(k)))
    if not r.get("any_location_hint", True):
        flags += badge("no location hint", "#F9AB00")
    hints = (f'<h4 style="margin:12px 0 4px 0">💬 Hints</h4>{ui.pre(r["hints_text"], 20)}'
             if r.get("has_hints") else "")

    agent = ""
    if results_root:
        ap = find_agent_patch(instance_id, results_root)
        agent = (f'<details open style="margin-top:8px"><summary style="cursor:pointer;font-weight:600">🤖 Agent patch '
                 f'(<code>{ui.esc(ap)}</code>)</summary>{render_diff(ap.read_text(errors="replace"), max_diff_lines)}</details>'
                 if ap else '<div style="margin-top:8px;color:#5F6368">🤖 No agent patch found in results.</div>')

    display(HTML(f"""
    <div style="border:1px solid #DADCE0;border-radius:14px;padding:16px 18px;color:#202124;background:#fff">
      <div style="font-size:20px;font-weight:700">{ui.esc(r['instance_id'])}
        <span style="font-size:13px;color:#5F6368;font-weight:400">· {ui.esc(r['repo'])} @ {ui.esc(str(r['base_commit'])[:10])}</span></div>
      <div style="margin:8px 0">{badge(f"{r['n_src_files']} file(s)")}{badge(f"{r['n_hunks']} hunk(s)", "#A142F4")}
        {badge(f"+{r['added']} / -{r['deleted']}", "#EA4335")}{badge(str(r['size_bucket']), "#5F6368")}{flags}</div>
      <div style="font-size:12px;color:#5F6368">gold files: <code>{ui.esc(', '.join(r['gold_files']))}</code>
        · symbols: <code>{ui.esc(', '.join(r['gold_symbols']) or '—')}</code></div>
      <h4 style="margin:12px 0 4px 0">📝 Issue</h4>{ui.pre(problem, 40)}
      {hints}
      <h4 style="margin:12px 0 4px 0">🩹 Reference patch</h4>{render_diff(r['patch'], max_diff_lines)}
      <details style="margin-top:8px"><summary style="cursor:pointer;font-weight:600">🧪 Test patch
        ({r['n_new_tests']} new test functions)</summary>{render_diff(r['test_patch'], 50)}</details>
      {agent}
    </div>"""))
