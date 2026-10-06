"""Tool verification: which agent tools really exist (README, harness files, sample, installed swegemma)."""

import inspect
import re
from pathlib import Path

import pandas as pd

EXPECTED_TOOLS = {
    "run_command": "execution", "submit_patch": "execution", "get_status": "execution",
    "read_file": "filesystem", "edit_file": "filesystem", "write_file": "filesystem",
    "search_similar_code": "code intelligence", "get_code_neighbors": "code intelligence",
    "get_code_subgraph": "code intelligence",
}
TEXT_EXTS = {".py", ".md", ".txt", ".yaml", ".yml", ".json", ".toml", ".cfg", ".sh", ".ini"}


def text_corpus(dirs, max_file_bytes=2_000_000, max_files=4000):
    """Concatenate all small text files under dirs into one string (for grepping)."""
    chunks = []
    for d in dirs:
        if not d or not Path(d).exists():
            continue
        for p in sorted(Path(d).rglob("*")):
            if len(chunks) >= max_files:
                break
            if p.is_file() and p.suffix.lower() in TEXT_EXTS:
                try:
                    if p.stat().st_size <= max_file_bytes:
                        chunks.append(p.read_text(encoding="utf-8", errors="ignore"))
                except OSError:
                    pass
    return "\n".join(chunks)


def installed_tools():
    """Tool names registered by the installed swegemma (keys of swegemma.tools.create_tools), or set() if missing."""
    try:
        from swegemma import tools as st
        return set(re.findall(r"""['"](\w+)['"]\s*:\s*make_""", inspect.getsource(st.create_tools)))
    except Exception:
        return set()


def verify_tools(readme, data_dir):
    """Grep each expected tool in 4 sources. Returns (table, available_tools, other_readme_callables)."""
    data_dir = Path(data_dir)
    corpus_harness = text_corpus([data_dir / d for d in ("sandbox", "docker")])
    corpus_sample = text_corpus([p for p in data_dir.iterdir() if "sample" in p.name.lower() and p.is_dir()])
    pkg = installed_tools()

    rows = []
    for tool, cat in EXPECTED_TOOLS.items():
        pat = re.compile(r"\b" + re.escape(tool) + r"\b")
        hits = {"README": bool(pat.search(readme)), "harness sources": bool(pat.search(corpus_harness)),
                "sample submission": bool(pat.search(corpus_sample)), "swegemma pkg": tool in pkg}
        rows.append({"tool": tool, "category": cat, **{k: "✅" if v else "—" for k, v in hits.items()},
                     "verified": any(hits.values())})
    table = pd.DataFrame(rows)

    have_evidence = bool(readme or corpus_harness or corpus_sample or pkg)
    available = list(table.loc[table["verified"], "tool"]) if have_evidence else list(EXPECTED_TOOLS)
    unknown_pkg = sorted(pkg - set(EXPECTED_TOOLS))        # tools in swegemma we did not expect
    other = sorted(set(re.findall(r"`([a-z_][a-z0-9_]{2,})\(", readme)) - set(EXPECTED_TOOLS))
    return table, available, {"have_evidence": have_evidence, "unknown_pkg_tools": unknown_pkg, "other_readme": other}


def style_verified(v):
    """Green for True, red for False (for Styler.map)."""
    return ("background-color:#E6F4EA;color:#137333;font-weight:600" if v is True else
            "background-color:#FCE8E6;color:#C5221F;font-weight:600" if v is False else "")
