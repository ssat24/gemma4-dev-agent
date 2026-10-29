#!/usr/bin/env python3
"""Send one aider session to Langfuse as a trace (study tool, not part of submission/).

usage: .venv/bin/python scripts/aider_to_langfuse.py <task_id> [work_dir] [pytest_exit_code]
Reads <work_dir>/.aider.llm.history (exact prompts + replies, written by scripts/aider_task.sh)
or, if missing, <work_dir>/.aider.chat.history.md (what you saw in the terminal).
Keys come from .env (LANGFUSE_*). Re-run any time: each run makes a new trace.
"""
import os, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for line in (ROOT / ".env").read_text().splitlines():
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip("\"'"))

from langfuse import Langfuse, propagate_attributes

task = sys.argv[1]
work = Path(sys.argv[2] if len(sys.argv) > 2 else f"/tmp/aider_{task}")
rc = int(sys.argv[3]) if len(sys.argv) > 3 else None   # pytest exit code from aider_verify.sh
lf = Langfuse(environment="development")
assert lf.auth_check(), "langfuse auth failed"

llm = work / ".aider.llm.history"
turns = []   # (kind, input, output)
if llm.exists():
    parts = re.split(r"^(TO LLM|LLM RESPONSE) \d{4}-[\d\-T:]+\n", llm.read_text(), flags=re.M)
    last_in = ""
    for tag, body in zip(parts[1::2], parts[2::2]):
        if tag == "TO LLM":
            last_in = body
        else:
            turns.append(("llm-call", last_in, body))
else:
    chat = (work / ".aider.chat.history.md").read_text()
    for blk in re.split(r"^#### ", chat, flags=re.M)[1:]:
        user, _, rest = blk.partition("\n")
        turns.append(("chat-turn", user, rest.strip()))

diff = os.popen(f"git -C {work} diff -- . ':!.aider*' ':!ISSUE.txt'").read()
issue = (work / "ISSUE.txt").read_text() if (work / "ISSUE.txt").exists() else task

with propagate_attributes(session_id=f"aider-{task}", tags=[task, "aider", "gemma4:31b"], trace_name="aider-solve"):
    root = lf.start_observation(name="aider-solve", as_type="agent", input=issue, metadata={"work": str(work)})
    for i, (kind, inp, out) in enumerate(turns, 1):
        if kind == "llm-call":
            g = root.start_observation(name=f"llm-call-{i}", as_type="generation", model="gemma4:31b", input=inp[-20000:], output=out)
        else:
            g = root.start_observation(name=f"chat-turn-{i}", as_type="span", input=inp, output=out)
        g.end()
    root.update(output=diff or "(no source changes)").end()
    root.score_trace(name="made_edit", value=float(bool(diff.strip())), data_type="BOOLEAN")
    if rc is not None:
        root.score_trace(name="resolved", value=float(rc == 0), data_type="BOOLEAN")
    print(f"{len(turns)} turns, diff {len(diff)} chars ->", lf.get_trace_url(trace_id=root.trace_id))
lf.flush()
