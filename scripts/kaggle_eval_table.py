"""Print the per-task table + pass rates from a downloaded kaggle_eval results.jsonl.
Usage: python3 scripts/kaggle_eval_table.py <results.jsonl or run dir> [--write-gradeable FILE]   (gold run: PASS = gradeable)"""
import json
import sys
from pathlib import Path

p = Path(sys.argv[1])
p = p / "results.jsonl" if p.is_dir() else p
rows = [json.loads(ln) for ln in p.read_text().splitlines() if ln.strip()]
print(f"{'task':20} {'split':5} {'result':6} {'calls':>5} {'turns':>5} {'min':>5}  {'stop':14} {'patch':>6}")
for r in rows:
    print(f"{r['instance_id']:20} {r.get('split', ''):5} {'PASS' if r.get('passed') else 'FAIL':6} "
          f"{str(r.get('tool_calls', '-')):>5} {str(r.get('turns', '-')):>5} {str(r.get('minutes', '-')):>5}  "
          f"{str(r.get('stop_reason', '-')):14} {str(r.get('patch_chars', '-')):>6}"
          + (f"  ERR: {r['error'][:80]!r}" if r.get("error") else ""))
print()
for name, sel in [*[(s, [r for r in rows if r.get("split") == s]) for s in sorted({r.get("split") for r in rows})],
                  ("all", rows)]:
    n = sum(bool(r.get("passed")) for r in sel)
    print(f"{name:6} {n}/{len(sel)} = {n / max(len(sel), 1):.1%}")

if "--write-gradeable" in sys.argv:
    out = Path(sys.argv[sys.argv.index("--write-gradeable") + 1])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("# tasks whose GOLD patch passes the Kaggle grader (scripts/kaggle_eval.sh gold)\n"
                   + "".join(f"{r['instance_id']}\n" for r in rows if r.get("passed")))
    print("wrote", out)
