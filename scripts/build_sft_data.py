#!/usr/bin/env python3
"""Build SFT data (chat jsonl) from PASSING 31B trajectories (rejection sampling).
Usage: python3 scripts/build_sft_data.py [out_dir]
Reads results/kaggle_eval/*/tasks/<id>/{trace.json,grade.txt} + results.jsonl 'passed'.
Splits by task (10% held out). One example per run = full message list (chat format).
Dedup: max 3 passing runs per task. Stats printed. Local only (results/ is gitignored)."""
import json, glob, os, random, sys, collections
out = sys.argv[1] if len(sys.argv) > 1 else "research/finetune/data"
os.makedirs(out, exist_ok=True)
by_task = collections.defaultdict(list)
for rj in glob.glob("results/kaggle_eval/*/results.jsonl"):
    base = os.path.dirname(rj)
    for l in open(rj):
        try: r = json.loads(l)
        except Exception: continue
        if not r.get("passed"): continue
        tp = f"{base}/tasks/{r['instance_id']}/trace.json"
        if os.path.exists(tp):
            by_task[r["instance_id"]].append((r.get("tool_calls", 99), tp))
def conv(tp):
    msgs = []
    for m in json.load(open(tp)):
        m = dict(m)
        tc = m.get("tool_calls")
        if isinstance(tc, str):
            try: m["tool_calls"] = json.loads(tc.replace("'", '"'))
            except Exception: m["tool_calls"] = tc  # keep raw; fix when template known
        msgs.append(m)
    return {"messages": msgs}
tasks = sorted(by_task); random.Random(0).shuffle(tasks)
nval = max(1, len(tasks) // 10); val = set(tasks[:nval])
ntr = nvl = 0
with open(f"{out}/train.jsonl", "w") as ft, open(f"{out}/valid.jsonl", "w") as fv:
    for t in tasks:
        for _, tp in sorted(by_task[t])[:3]:
            (fv if t in val else ft).write(json.dumps(conv(tp)) + "\n")
            if t in val: nvl += 1
            else: ntr += 1
print(f"tasks={len(tasks)} train_examples={ntr} valid_examples={nvl}")
