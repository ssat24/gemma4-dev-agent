"""HTML display helpers and safe() section runner."""

import html
from contextlib import contextmanager

from IPython.display import HTML, display


def esc(s):
    """Escape text so it shows safely inside HTML."""
    return html.escape(str(s))


def callout(msg, kind="info"):
    """Coloured message box: info 💡 / ok ✅ / warn ⚠️ / err ⛔."""
    bg, bd, icon = {"info": ("#E8F0FE", "#4285F4", "💡"), "ok": ("#E6F4EA", "#34A853", "✅"),
                    "warn": ("#FEF7E0", "#F9AB00", "⚠️"), "err": ("#FCE8E6", "#EA4335", "⛔")}[kind]
    display(HTML(f'<div style="background:{bg};border-left:5px solid {bd};padding:10px 14px;'
                 f'border-radius:6px;margin:6px 0;color:#202124">{icon} {msg}</div>'))


def kpis(items):
    """Row of number cards, e.g. kpis([("Tasks", 129), ("Repos", 4)])."""
    cards = "".join(
        f'<div style="flex:1;min-width:130px;background:#fff;border:1px solid #DADCE0;border-radius:12px;'
        f'padding:10px 14px;margin:4px;box-shadow:0 1px 2px rgba(60,64,67,.15)">'
        f'<div style="font-size:12px;color:#5F6368">{esc(label)}</div>'
        f'<div style="font-size:22px;font-weight:700;color:#1A73E8">{esc(value)}</div></div>'
        for label, value in items)
    display(HTML(f'<div style="display:flex;flex-wrap:wrap;margin:4px 0 10px 0">{cards}</div>'))


def details(summary, body_html):
    """Collapsible block."""
    display(HTML(f'<details style="margin:4px 0"><summary style="cursor:pointer;font-weight:600">'
                 f'{esc(summary)}</summary>{body_html}</details>'))


def pre(text, max_lines=80):
    """Code block as HTML, capped at max_lines."""
    lines = str(text).splitlines()
    more = f"\n… ({len(lines) - max_lines} more lines)" if len(lines) > max_lines else ""
    return ('<pre style="font-size:12px;background:#F8F9FA;color:#202124;padding:10px;border-radius:8px;overflow-x:auto">'
            + esc("\n".join(lines[:max_lines]) + more) + "</pre>")


def human_bytes(n):
    """21474836480 → '20.0 GB'."""
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if n < 1024:
            return f"{n:,.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024
    return f"{n:.1f} PB"


@contextmanager
def safe(name):
    """Run a section; on failure show a warning instead of crashing Run All."""
    try:
        yield
    except Exception as e:
        callout(f"<b>{esc(name)}</b> skipped: <code>{esc(type(e).__name__)}: {esc(e)}</code>", "warn")
