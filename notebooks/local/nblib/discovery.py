"""Data discovery: repo paths, data inventory, harness README facts."""

import os
import re
import textwrap
from collections import Counter
from pathlib import Path

import pandas as pd


def find_root(start=None):
    """Walk up from start (default cwd) until data/tasks.jsonl is found."""
    root = Path(start or Path.cwd()).resolve()
    while not (root / "data" / "tasks.jsonl").exists() and root != root.parent:
        root = root.parent
    if not (root / "data" / "tasks.jsonl").exists():
        raise FileNotFoundError("data/tasks.jsonl not found above " + str(start or Path.cwd()))
    return root


def dir_stats(path, max_files=200_000):
    """Count files, total size and top extensions under path (stops at max_files)."""
    n, size, exts, truncated = 0, 0, Counter(), False
    for dp, _, fns in os.walk(path):
        for f in fns:
            n += 1
            try:
                size += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
            name = f.lower()
            ext = ".tar.gz" if name.endswith(".tar.gz") else (Path(f).suffix.lower() or "(none)")
            exts[ext] += 1
            if n >= max_files:
                truncated = True
                break
        if truncated:
            break
    return n, size, exts, truncated


def data_inventory(data_dir, human_bytes):
    """One row per entry in data_dir: files, size, top extensions."""
    rows = []
    for e in sorted(Path(data_dir).iterdir()):
        if e.is_dir():
            n, s, exts, tr = dir_stats(e)
            kind = "📁"
        else:
            n, s, exts, tr = 1, e.stat().st_size, Counter({e.suffix or "(none)": 1}), False
            kind = "📄"
        rows.append({"": kind, "entry": e.name, "files": f"{n:,}{'+' if tr else ''}", "size": human_bytes(s),
                     "top extensions": ", ".join(f"{k} ×{v}" for k, v in exts.most_common(4))})
    return pd.DataFrame(rows)


def readme_lines(readme, pattern, max_hits=3):
    """First max_hits README lines matching pattern (used as evidence)."""
    hits = []
    for line in readme.splitlines():
        if re.search(pattern, line, flags=re.I) and line.strip():
            hits.append(textwrap.shorten(line.strip(), 170))
            if len(hits) >= max_hits:
                break
    return hits


def detect_context_limit(text):
    """Look for max_model_len / context-window numbers; return (value, evidence line)."""
    pats = [r"max[_ -]?model[_ -]?len\D{0,20}?(\d{1,3}(?:[,_]\d{3})+|\d{4,7})",
            r"context(?:[ -]window|[ -]length|[ -]limit|[ -]ceiling)?\D{0,40}?(\d{1,3}(?:[,_]\d{3})+|\d{4,7})\s*(?:tokens)?"]
    for pat in pats:
        for line in text.splitlines():
            m = re.search(pat, line, flags=re.I)
            if m:
                v = int(re.sub(r"[,_]", "", m.group(1)))
                if 2048 <= v <= 2_000_000:
                    return v, line.strip()
    return None, None


FACT_TOPICS = [
    ("Context / tokens", r"max_model_len|context|token"),
    ("Turn / call budget", r"turn|budget|max[_ ]?calls?"),
    ("Time limits", r"timeout|wall|second|minute"),
    ("Hardware", r"\bGPU|L4|A100|H100|TPU|vLLM"),
    ("Submission rules", r"submission|archive|\.zip|extension|adapter|LoRA"),
    ("Scoring", r"score|metric|pass|resolved|pytest"),
]


def read_harness_readme(data_dir, cfg):
    """Read HARNESS_README.md; resolve context limit (CFG override → README → fallback) and key facts."""
    path = Path(data_dir) / "HARNESS_README.md"
    text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
    value, evidence = detect_context_limit(text)
    limit = cfg["context_limit"] or value or cfg["fallback_context_limit"]
    source = "CFG override" if cfg["context_limit"] else ("HARNESS_README.md" if value else "fallback (not found in README)")
    facts = pd.DataFrame([{"topic": topic, "evidence (README line)": line}
                          for topic, pat in FACT_TOPICS for line in readme_lines(text, pat)])
    return {"path": path, "text": text, "context_limit": limit, "source": source,
            "evidence": evidence, "facts": facts}
