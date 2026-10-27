"""Optimize prompts/system.md with GEPA (the engine behind dspy.GEPA) on real fast-loop runs.

Each rollout = notebooks/03-fast-loop.py on one task with a candidate prompt (AGENT_PROMPT env).
Feedback for the reflection LM = a digest of the run (stop reason, tool errors, repro/test habits, test tail).
Never writes submission/. Best prompt goes to research/candidates/best.md for human review.

Usage:
  .venv/bin/python research/prompt_opt/optimize_prompt.py                      # full run (resumes from --run-dir)
  .venv/bin/python research/prompt_opt/optimize_prompt.py --max-metric-calls 6 --train 2 --val 2 --run-dir research/gepa_smoke
  .venv/bin/python research/prompt_opt/optimize_prompt.py --confirm            # top-3 + seed on val + holdout, 2 seeds
  .venv/bin/python research/prompt_opt/optimize_prompt.py --lint FILE          # leak + token check only
  .venv/bin/python research/prompt_opt/optimize_prompt.py --reflect [TASK...]  # 1 candidate from existing runs, no rollouts
Env: REFLECT_LM = LiteLLM model id for the reflector (e.g. a Claude model). Default: Ollama Cloud gemma4:31b.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import tiktoken
from openai import OpenAI

from gepa import optimize
from gepa.core.adapter import EvaluationBatch

ROOT = Path(__file__).resolve().parents[2]
PY = ROOT / ".venv" / "bin" / "python"
SEED = ROOT / "prompts" / "system.md"
HARNESS = ROOT / "submission" / "prompts" / "harness_rules.md"
CANDS = ROOT / "research" / "candidates"
RUNS = ROOT / "build" / "opt"
TASKS = {r["instance_id"]: r for r in map(json.loads, (ROOT / "data" / "tasks.jsonl").open())}
ENC = tiktoken.get_encoding("cl100k_base")
ROLLOUT_TIMEOUT = 75 * 60   # fast loop stops itself at 60 min (MAX_TIME_MIN); this only catches hangs

REFLECT_TEMPLATE = """You improve the system prompt of a coding agent. The agent is a mid-size open model
(Gemma 4 31B, 32k token context) that fixes one GitHub issue per run in an unknown Python repo, using shell,
read_file, edit_file, write_file, code search tools and submit_patch. Hidden tests grade its git diff.

Current system prompt:
```
<curr_param>
```

Runs with this prompt (task, what the agent did, result, feedback):
```
<side_info>
```

Write an improved system prompt.
- Find the failure patterns that repeat across runs (process mistakes, tool misuse, wasted budget,
  context overflow, missing verification). Fix the biggest ones with clear, concrete rules.
- Rules must be GENERIC: they will be used on other repos. Never name a repo, file, path, function,
  class, test or fix from these runs.
- The model is weaker than you: short imperative rules beat explanations. Prefer changing or deleting
  rules over adding new ones. Keep what works. Stay under 2300 tokens.
- Keep the same overall structure and the facts about tools and limits.

Return only the new system prompt inside one ``` block."""


# --- candidate files + guards
def harness_block():
    text = HARNESS.read_text()
    return text[text.index("# HARNESS RULES"):]


def cand_hash(text):
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def prompt_file(text):
    """Candidate + HARNESS RULES block, same assembly as scripts/sync_prompt.sh."""
    CANDS.mkdir(parents=True, exist_ok=True)
    p = CANDS / f"{cand_hash(text)}.md"
    if not p.exists():
        p.write_text(text.rstrip("\n") + "\n\n" + harness_block())
    return p


def banned_terms(ids):
    """Task-specific strings (paths, changed def/class names) from these tasks' patches. Seed words allowed."""
    seed = SEED.read_text()
    terms = set()
    for t in ids:
        for diff in (TASKS[t]["patch"], TASKS[t]["test_patch"]):
            terms |= {m for m in re.findall(r"^\+\+\+ b/(\S+)", diff, re.M)}
            terms |= {m for m in re.findall(r"^[+-]\s*(?:async\s+)?(?:def|class)\s+(\w+)", diff, re.M)
                      if len(m) >= 5 and ("_" in m.strip("_") or re.search(r"[a-z][A-Z]", m))}
    return sorted(x for x in terms if x not in seed)


def lint(text, banned, max_tokens):
    """None if ok, else the reason. Rejected candidates score 0 without a rollout."""
    hits = [b for b in banned if b in text]
    if hits:
        return f"leak: task-specific names in prompt: {hits[:5]}"
    n = len(ENC.encode(text))
    return f"too long: {n} tokens > {max_tokens}" if n > max_tokens else None


# --- one rollout
def rollout(task, prompt, tag):
    """Run the fast loop on one task. Work dir = build/fast/<task> (shared venv), artifacts copied per candidate."""
    out = RUNS / tag / task
    out.mkdir(parents=True, exist_ok=True)
    work = ROOT / "build" / "fast" / task
    env = {**os.environ, "TASK": task, "AGENT_PROMPT": str(prompt)}
    try:
        r = subprocess.run([str(PY), "-u", str(ROOT / "notebooks" / "03-fast-loop.py")], cwd=ROOT, env=env,
                           capture_output=True, text=True, timeout=ROLLOUT_TIMEOUT)
        log = r.stdout + r.stderr
    except subprocess.TimeoutExpired as e:
        log = f"{e.stdout or ''}{e.stderr or ''}\nROLLOUT TIMEOUT"
    (out / "run.log").write_text(log if isinstance(log, str) else log.decode(errors="replace"))
    for f in ("run_log.json", "grade.txt", "patch.diff"):
        if (work / f).exists():
            shutil.copy(work / f, out / f)
    return out


def load_events(out):
    p = out / "run_log.json"
    return json.loads(p.read_text()) if p.exists() else []


def score_of(out):
    """1 for pass minus small step/context penalties, 0 for fail (same fields bench_fast.sh parses)."""
    ev = {e["kind"]: e for e in load_events(out)}
    if not ev.get("grade", {}).get("passed"):
        return 0.0
    steps = ev.get("stop", {}).get("steps", 0)
    peak = ev.get("tokens", {}).get("peak_vs_context", 0) or 0
    return round(1.0 - 0.002 * steps - (0.05 if peak > 0.9 else 0), 3)


def changed_files(diff):
    return set(re.findall(r"^\+\+\+ b/(\S+)", diff or "", re.M))


def digest(task, out):
    """Short text of the run for the reflector. Gold file names are compared, never shown."""
    events, row = load_events(out), TASKS[task]
    if not events:
        tail = (out / "run.log").read_text()[-1500:] if (out / "run.log").exists() else "(no log)"
        return f"Run crashed before finishing. Log tail:\n{tail}"
    ev = {e["kind"]: e for e in events}
    tools = [e for e in events if e["kind"] == "tool"]
    errors = {}
    for e in tools:
        res = e.get("result") or {}
        if res.get("status") == "error":
            k = f"{e['name']}: {res.get('error_type')}: {str(res.get('error_message'))[:120]}"
            errors[k] = errors.get(k, 0) + 1
    first_edit = next((e["step"] for e in tools if e["name"] in ("edit_file", "write_file")), None)
    ran_before_edit = any(e["name"] == "run_command" and "python" in str(e.get("args"))
                          for e in tools if first_edit is None or e["step"] < first_edit)
    tests = [str((e.get("args") or {}).get("command", ""))[:120] for e in tools
             if e["name"] == "run_command" and "pytest" in str(e.get("args"))]
    gold = {f for f in changed_files(row["patch"]) if "test" not in f}
    mine = changed_files((out / "patch.diff").read_text() if (out / "patch.diff").exists() else "")
    right_file = "no patch" if not mine else ("yes" if gold & mine else "no")
    actions = [f"{e['step']}. {e['name']} {json.dumps(e.get('args'))[:90]}"
               + (" -> ERROR" if (e.get("result") or {}).get("status") == "error" else "") for e in tools]
    if len(actions) > 40:
        actions = actions[:20] + [f"... ({len(actions) - 40} more) ..."] + actions[-20:]
    stop, grade = ev.get("stop", {}), ev.get("grade", {})
    pytest_tail = "\n".join(str(grade.get("pytest_tail", "")).splitlines()[-30:])
    return "\n".join([
        f"Result: {'PASS' if grade.get('passed') else 'FAIL'}. Stop: {stop.get('reason')}, steps {stop.get('steps')}, "
        f"minutes {stop.get('minutes')}, peak context {ev.get('tokens', {}).get('peak_vs_context')}",
        f"Edited a file the real fix changes: {right_file}",
        f"Ran a python script/check before the first edit: {'yes' if ran_before_edit else 'no'}",
        f"Test commands run ({len(tests)}): {tests[:5]}",
        "Tool errors: " + ("; ".join(f"{k} (x{n})" for k, n in errors.items()) or "none"),
        "Actions:", *actions,
        "Hidden test output (tail):", pytest_tail,
    ])[:6000]


# --- GEPA adapter
class FastLoopAdapter:
    propose_new_texts = None   # use GEPA's reflective proposer with REFLECT_TEMPLATE

    def __init__(self, banned, max_tokens, workers):
        self.banned, self.max_tokens, self.workers = banned, max_tokens, workers

    def evaluate(self, batch, candidate, capture_traces=False):
        text = candidate["system_prompt"]
        reason = lint(text, self.banned, self.max_tokens)
        if reason:
            print(f"✗ candidate {cand_hash(text)} rejected: {reason}")
            traj = [{"task": t, "digest": f"Prompt rejected before running: {reason}"} for t in batch]
            return EvaluationBatch(outputs=[None] * len(batch), scores=[0.0] * len(batch),
                                   trajectories=traj if capture_traces else None)
        prompt, tag = prompt_file(text), cand_hash(text)
        with ThreadPoolExecutor(self.workers) as pool:   # tasks in a batch are distinct → no shared work dir
            outs = list(pool.map(lambda t: rollout(t, prompt, tag), batch))
        scores = [score_of(o) for o in outs]
        print(f"· {tag}: {sum(s > 0 for s in scores)}/{len(batch)} pass on {batch}")
        traj = [{"task": t, "digest": digest(t, o)} for t, o in zip(batch, outs)] if capture_traces else None
        return EvaluationBatch(outputs=[str(o) for o in outs], scores=scores, trajectories=traj)

    def make_reflective_dataset(self, candidate, eval_batch, components_to_update):
        items = []
        for tr, s in zip(eval_batch.trajectories, eval_batch.scores):
            issue = TASKS[tr["task"]]["problem_statement"][:500]
            items.append({"Inputs": {"issue (start)": issue}, "Generated Outputs": tr["digest"],
                          "Feedback": "Solved." if s > 0 else
                          "Failed. Find the process mistake that caused it and a generic rule that prevents it."})
        return {c: items for c in components_to_update}


def reflection_lm():
    if os.environ.get("REFLECT_LM"):
        return os.environ["REFLECT_LM"]   # LiteLLM model id, gepa calls it directly
    client = OpenAI(base_url="https://ollama.com/v1", api_key=os.environ["OLLAMA_API_KEY"], max_retries=5)

    def call(prompt):
        msgs = prompt if isinstance(prompt, list) else [{"role": "user", "content": prompt}]
        r = client.chat.completions.create(model="gemma4:31b", messages=msgs, max_tokens=16384,
                                           reasoning_effort="high")
        return r.choices[0].message.content or ""
    return call


def read_ids(name, n=None):
    ids = (ROOT / "research" / "tasks" / f"{name}.txt").read_text().split()
    return ids[:n] if n else ids


# --- confirm: top candidates + seed on val + holdout, several seeds
def confirm(args):
    res = json.loads((Path(args.run_dir) / "result.json").read_text())
    order = sorted(range(len(res["candidates"])), key=lambda i: -res["val_aggregate_scores"][i])
    picks = list(dict.fromkeys([0] + order[:args.top]))   # 0 = seed
    tasks = read_ids("val") + read_ids("holdout")
    adapter = FastLoopAdapter([], 10 ** 6, args.workers)  # no lint: these already passed it
    rows = []
    for i in picks:
        text = res["candidates"][i]["system_prompt"]
        for s in range(args.seeds):
            b = adapter.evaluate(tasks, {"system_prompt": text})
            n = len(read_ids("val"))
            rows.append((i, cand_hash(text), s, sum(x > 0 for x in b.scores[:n]), sum(x > 0 for x in b.scores[n:])))
            print(f"cand {i} {cand_hash(text)} seed {s}: val {rows[-1][3]}/{n} holdout {rows[-1][4]}/{len(tasks) - n}")
    with (ROOT / "research" / "confirm.tsv").open("a") as f:
        f.writelines("\t".join(map(str, r)) + "\n" for r in rows)
    best = max(picks, key=lambda i: sum(r[4] for r in rows if r[0] == i))
    seed_h = sum(r[4] for r in rows if r[0] == 0)
    best_h = sum(r[4] for r in rows if r[0] == best)
    print(f"seed holdout total {seed_h}, best cand {best} holdout total {best_h}")
    if best != 0 and best_h - seed_h >= 2:
        (CANDS / "best.md").write_text(res["candidates"][best]["system_prompt"])
        print("→ research/candidates/best.md (review, then copy into prompts/system.md + sync_prompt.sh)")
    else:
        print("no candidate beats the seed by ≥ 2 holdout passes: keep the current prompt")


def reflect_once(args):
    """One reflection step on runs that already exist in build/fast/<task> (no rollouts). Writes one candidate."""
    tasks = args.reflect or sorted(p.parent.name for p in (ROOT / "build" / "fast").glob("*/run_log.json")
                                   if any(e["kind"] == "tool" for e in load_events(p.parent)))
    seed, outs = SEED.read_text(), [ROOT / "build" / "fast" / t for t in tasks]
    ds = FastLoopAdapter(None, None, 1).make_reflective_dataset(
        None, EvaluationBatch(outputs=None, scores=[score_of(o) for o in outs],
                              trajectories=[{"task": t, "digest": digest(t, o)} for t, o in zip(tasks, outs)]),
        ["system_prompt"])["system_prompt"]
    side = "\n\n".join(f"## Run {i + 1}\n### Issue (start)\n{d['Inputs']['issue (start)']}\n### What the agent did\n"
                       f"{d['Generated Outputs']}\n### Feedback\n{d['Feedback']}" for i, d in enumerate(ds))
    print(f"reflecting on {len(tasks)} runs ({sum(score_of(o) > 0 for o in outs)} pass): {tasks}")
    reply = reflection_lm()(REFLECT_TEMPLATE.replace("<curr_param>", seed).replace("<side_info>", side))
    blocks = re.findall(r"```(?:\w+)?\n(.*?)```", reply, re.S)
    new = (max(blocks, key=len) if blocks else reply).strip() + "\n"
    p = CANDS / f"{cand_hash(new)}.md"
    CANDS.mkdir(parents=True, exist_ok=True)
    p.write_text(new)
    reason = lint(new, banned_terms(tasks + read_ids("train") + read_ids("val")), args.max_tokens)
    print(f"→ {p.relative_to(ROOT)}: {len(ENC.encode(new))} tokens (seed {len(ENC.encode(seed))}), "
          f"lint: {reason or 'ok'}\n  diff: diff prompts/system.md {p.relative_to(ROOT)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-metric-calls", type=int, default=200)
    ap.add_argument("--train", type=int)
    ap.add_argument("--val", type=int)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--max-tokens", type=int, default=2500)
    ap.add_argument("--run-dir", default=str(ROOT / "research" / "gepa_run"))
    ap.add_argument("--confirm", action="store_true")
    ap.add_argument("--top", type=int, default=3)
    ap.add_argument("--seeds", type=int, default=2)
    ap.add_argument("--lint")
    ap.add_argument("--reflect", nargs="*", help="one reflection on existing build/fast runs (default: all)")
    args = ap.parse_args()
    if args.reflect is not None:
        return reflect_once(args)

    train, val = read_ids("train", args.train), read_ids("val", args.val)
    banned = banned_terms(read_ids("train") + read_ids("val"))
    if args.lint:
        print(lint(Path(args.lint).read_text(), banned, args.max_tokens) or "ok")
        return
    if args.confirm:
        return confirm(args)

    seed = SEED.read_text()
    print(f"seed {cand_hash(seed)}: {len(ENC.encode(seed))} tokens, {len(banned)} banned terms, "
          f"train {len(train)}, val {len(val)}, budget {args.max_metric_calls} rollouts")
    result = optimize(
        seed_candidate={"system_prompt": seed}, trainset=train, valset=val,
        adapter=FastLoopAdapter(banned, args.max_tokens, args.workers),
        reflection_lm=reflection_lm(), reflection_prompt_template=REFLECT_TEMPLATE,
        reflection_minibatch_size=3, candidate_selection_strategy="pareto", use_merge=True,
        max_metric_calls=args.max_metric_calls, cache_evaluation=True, run_dir=args.run_dir,
        perfect_score=1.0, skip_perfect_score=False, raise_on_exception=False, seed=0)

    rd = Path(args.run_dir)
    (rd / "result.json").write_text(json.dumps(result.to_dict(), indent=1, default=str))
    with (ROOT / "research" / "opt_log.tsv").open("w") as f:
        f.write("idx\thash\tparents\tval_score\ttokens\n")
        for i, c in enumerate(result.candidates):
            t = c["system_prompt"]
            f.write(f"{i}\t{cand_hash(t)}\t{result.parents[i]}\t{result.val_aggregate_scores[i]:.3f}\t"
                    f"{len(ENC.encode(t))}\n")
    best = result.best_candidate["system_prompt"]
    (CANDS / "best_val.md").write_text(best)
    print(f"best on val: {cand_hash(best)} score {result.val_aggregate_scores[result.best_idx]:.3f} "
          f"(seed {result.val_aggregate_scores[0]:.3f}) → research/candidates/best_val.md. Next: --confirm")


if __name__ == "__main__":
    main()
