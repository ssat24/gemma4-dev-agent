"""Failure triage for one autoprompt run: why did each failed task fail? (the "error analysis" step of the loop)
Usage: .venv/bin/python research/autoprompt/triage.py results/autoprompt/<bundle>_<ts>
Classes (first match wins):
  EMPTY         no patch at all (score 0 for sure)
  CAP           ran into max_tool_calls / max_time with a patch (edit came too late or search never ended)
  UNGUESSABLE   hidden test fails on a name/argument the issue never gave (ImportError, unexpected keyword, missing attr)
                -> not fixable by prompts, do not tune on it
  BEHAVIOUR     patch applied, tests ran, assertion differs (wrong or partial fix) -> the class prompts can move
  INFRA         anything else (crash, no grade)
Also prints stage overhead: calls spent in repo_mapper/architect before the editor.
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

run = Path(sys.argv[1])
work = Path("/tmp/fast_ap") / re.sub(r"_\d{8}_\d{6}$", "", run.name)
UNGUESSABLE = re.compile(r"cannot import name|ModuleNotFoundError|unexpected keyword argument|has no attribute|"
                         r"KeyError: 'WWW|NameError|ImportError")
rows = [json.loads(ln) for ln in (run / "results.jsonl").read_text().splitlines() if ln.strip()]
classes, detail = Counter(), []
for r in rows:
    if r["passed"]:
        continue
    t = r["instance_id"]
    grade = (work / t / "grade.txt")
    grade = grade.read_text(errors="replace") if grade.exists() else ""
    log = (run / "logs" / f"{t}.log").read_text(errors="replace")
    stage = len(re.findall(r"↳ \[(?:repo_mapper|architect)\] (?:run_command|read_file)", log))
    if not r["patch_chars"]:
        c = "EMPTY"
    elif r["stop"] in ("max_tool_calls", "max_time", "max_turns"):
        c = "CAP"
    elif UNGUESSABLE.search(grade):
        c = "UNGUESSABLE"
    elif "assert" in grade or "FAILED" in grade:
        c = "BEHAVIOUR"
    else:
        c = "INFRA"
    classes[c] += 1
    detail.append((t, c, r["calls"], stage, r["patch_chars"]))
n, p = len(rows), sum(r["passed"] for r in rows)
print(f"{run.name}: {p}/{n} passed, mean calls {sum(r['calls'] or 0 for r in rows) / n:.1f}")
for t, c, calls, stage, chars in sorted(detail, key=lambda d: d[1]):
    print(f"  {c:12} {t:22} calls={calls} stage_calls={stage} patch={chars}")
print("classes:", dict(classes))
fixable = classes["CAP"] + classes["BEHAVIOUR"] + classes["EMPTY"]
print(f"prompt-movable (EMPTY+CAP+BEHAVIOUR): {fixable}; unguessable: {classes['UNGUESSABLE']}; "
      f"ceiling if all movable were fixed: {p + fixable}/{n}")
