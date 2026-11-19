#!/usr/bin/env python3
"""GEPA optimiser for the system prompt text OUTSIDE the FIXED RULES block (see automl/gepa/README.md).

Run with the isolated env:  ~/.venvs/gepa/bin/python automl/gepa/optimize.py --dry-run
API (gepa 0.1.4): gepa.optimize_anything.optimize_anything(seed_candidate=str, batch_evaluator=..., dataset=train ids,
valset=val ids, objective=..., background=..., config=GEPAConfig(...)). One `metric call` = one task rollout.
"""
import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lib  # noqa: E402

from gepa.optimize_anything import (  # noqa: E402
    EngineConfig, GEPAConfig, ReflectionConfig, optimize_anything, make_litellm_lm)

OBJECTIVE = (
    "Improve the SYSTEM PROMPT of an autonomous software-engineering agent. The agent gets one GitHub-style issue for a "
    "small Python repository it has never seen, works in a sandbox with 6 tools (run_command, read_file, edit_file, "
    "write_file, get_status, submit_patch), and has a hard budget of 28 tool calls and 8 minutes. A rollout scores 1 if "
    "the hidden tests of the issue pass on the agent's final working tree, else 0. The model is a mid-size open model, "
    "so short, concrete, ordered instructions work better than long prose. Maximise the pass rate on unseen tasks."
)
BACKGROUND = (
    "HARD CONSTRAINTS for the new prompt text:\n"
    "- It must be GENERIC. Never mention any repository, package or library name, task id, file name, function, class or "
    "test name, issue text, or patch content from the evaluation data above. Describe habits and procedures only. "
    "Proposals that name such things are rejected without being run.\n"
    "- Keep the whole text under {limit} characters (shorter is better; simpler wins ties).\n"
    "- Do NOT use triple-backtick code fences inside the prompt (single backticks are fine).\n"
    "- A fixed rules block is inserted ABOVE your text automatically. Do not copy, repeat, reword or contradict it. "
    "It says (between the lines of equals signs):\n==========\n{block}\n==========\n"
    "- Do not mention the tools search_similar_code, get_code_neighbors or get_code_subgraph.\n"
    "- Never tell the agent to create, edit or delete test files or to run a whole test suite.\n"
    "HOW TO READ THE FEEDBACK: each example is one task rollout. 'Failure tags': bad_edit = broken syntax/patch; "
    "too_much_iteration = budget burnt or edit came too late; wrong_tool_selection = broke a rule; tool_format_leak = a "
    "tool call written as plain text instead of a real call (the turn is wasted); understanding_failure = empty patch or "
    "wrong files; wrong_fix = right file, tests still fail; env_blocked = sandbox fault, ignore. Look for patterns that "
    "repeat across several examples, not for one-off details. Keep what works in the current prompt; change a few things, "
    "do not rewrite everything."
)


class Run:
    """Holds paths, logs every candidate evaluation, and guards against runaway infra failure."""

    def __init__(self, out: Path, seed_text: str, concurrency: int, max_hours: float):
        self.out, self.seed, self.conc = out, seed_text, concurrency
        self.max_hours, self.t0 = max_hours, time.time()
        self.lock = threading.Lock()
        self.bad_batches = 0
        self.n_evals = 0
        for d in ("candidates", "evals", "logs", "stage"):
            (out / d).mkdir(parents=True, exist_ok=True)

    def log(self, *a):
        line = time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a)
        print(line, flush=True)
        with open(self.out / "gepa_harness.log", "a") as f:
            f.write(line + "\n")

    # ---- GEPA batch_evaluator: pairs = [(candidate_text, task_id), ...] ----
    def batch_evaluator(self, pairs):
        groups = {}
        for i, (cand, tid) in enumerate(pairs):
            groups.setdefault(cand, []).append((i, tid))
        out = [None] * len(pairs)
        for cand, items in groups.items():
            ids = [t for _, t in items]
            res = self.eval_candidate(cand, ids)
            for i, tid in items:
                out[i] = (1.0 if res[tid]["resolved"] else 0.0, lib.side_info(res[tid]))
        return out

    def eval_candidate(self, cand: str, ids):
        with self.lock:
            self.n_evals += 1
            k = self.n_evals
        h = lib.chash(cand)
        full, why = lib.validate_candidate(cand, self.seed, self.out / "stage")
        (self.out / "candidates" / f"{h}.candidate.md").write_text(cand)
        if full is None:
            self.log(f"[eval {k}] cand {h} REJECTED ({len(ids)} tasks scored 0, no rollout): {why}")
            rec = {"k": k, "cand": h, "rejected": why, "tasks": ids, "passed": 0, "n": len(ids)}
            self._append(rec)
            return {t: _rejected(t, why) for t in ids}
        (self.out / "candidates" / f"{h}.system.md").write_text(full)
        self.log(f"[eval {k}] cand {h} ({len(full)} chars): {len(ids)} rollouts, concurrency {self.conc}")
        skip = lib.learned_blocked() & set(ids)  # sandbox-faulted tasks: score 0 for every candidate, no rollout
        run_ids = [t for t in ids if t not in skip]
        if skip:
            self.log(f"[eval {k}] skipping {len(skip)} learned env_blocked task(s): {sorted(skip)}")
        res, info = lib.run_batch(full, run_ids, f"{k:03d}_{h}", self.out, self.conc, tag="g", log=self.log) \
            if run_ids else ({}, {"label": f"{k:03d}_{h}", "n": 0, "passed": 0, "mean": 0.0, "wall_min": 0,
                                  "wall_min_per_rollout": 0, "mean_task_min": 0, "no_result": [], "results_dirs": []})
        for t in skip:
            res[t] = {"task": t, "resolved": False, "learned_blocked": True, "tags": ["env_blocked"],
                      "primary": "env_blocked", "tool_calls": 0, "minutes": 0, "patch_size": 0, "empty_patch": True,
                      "tool_format_leak": False, "first_edit_call": None, "commands": [], "final_message": "",
                      "test_tail": ""}
        info["n_requested"], info["skipped_env_blocked"] = len(ids), sorted(skip)
        (self.out / "evals" / f"{k:03d}_{h}.json").write_text(json.dumps({"info": info, "tasks": res}, indent=1))
        self.log(f"[eval {k}] cand {h}: pass {info['passed']}/{info['n']}  wall {info['wall_min']} min "
                 f"({info['wall_min_per_rollout']} min/rollout wall, {info['mean_task_min']} min/task mean)  "
                 f"no_result={len(info['no_result'])}")
        self._append({"k": k, "cand": h, **info, "per_task": {t: [r["resolved"], r["primary"]] for t, r in res.items()}})
        with self.lock:
            self.bad_batches = self.bad_batches + 1 if run_ids and len(info["no_result"]) == len(run_ids) else 0
        return res

    def _append(self, rec):
        with self.lock, open(self.out / "evals.jsonl", "a") as f:
            f.write(json.dumps(rec) + "\n")

    # ---- GEPA stopper ----
    def __call__(self, gepa_state):
        if time.time() - self.t0 > self.max_hours * 3600:
            self.log("STOP: --max-hours reached")
            return True
        if self.bad_batches >= 2:
            self.log("STOP: two batches in a row produced no result at all (infrastructure down?)")
            return True
        return False


def _rejected(tid, why):
    return {"task": tid, "resolved": False, "no_result": True, "tags": [], "primary": None, "tool_calls": 0,
            "minutes": 0, "patch_size": 0, "empty_patch": True, "tool_format_leak": False, "first_edit_call": None,
            "commands": [], "final_message": "", "test_tail": "", "_rejected": why}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--budget", type=int, default=300, help="max metric calls = task rollouts (incl. seed eval on val)")
    ap.add_argument("--minibatch", type=int, default=4, help="train tasks per reflection step (K)")
    ap.add_argument("--dry-run", action="store_true", help="5 train tasks, val=2 of them, seed + 1 reflection, budget 8")
    ap.add_argument("--seed-file", help="prompt file used as seed (default v000 system.md); FIXED block is stripped")
    ap.add_argument("--out", help="output dir (default build/gepa/<timestamp>/)")
    ap.add_argument("--concurrency", type=int, default=4, help="parallel rollouts inside one swegemma run")
    ap.add_argument("--reflection-model", default="ollama_chat/gemma4:31b")
    ap.add_argument("--reflection-effort", default="medium", help="reasoning_effort for the reflection LM ('' = off)")
    ap.add_argument("--reflection-max-tokens", type=int, default=16000)
    ap.add_argument("--max-hours", type=float, default=24.0)
    ap.add_argument("--split-seed", type=int, default=20261114)
    ap.add_argument("--seed", type=int, default=0, help="GEPA RNG seed")
    ap.add_argument("--acceptance", default="strict_improvement", choices=["strict_improvement", "improvement_or_equal"])
    ap.add_argument("--show-split", action="store_true")
    a = ap.parse_args()

    train, val, info = lib.make_split(a.split_seed)
    if a.show_split:
        print(json.dumps({"info": info, "train": train, "val": val}, indent=1))
        return 0
    budget, minibatch = a.budget, a.minibatch
    if a.dry_run:
        import csv  # easiest train tasks first so the dry run can show passes
        rank = {"easy": 0, "medium": 1, "hard": 2}
        diff = {r["task"]: rank.get(r["difficulty"], 3)
                for r in csv.DictReader(open(lib.ROOT / "automl" / "task_classes.csv"))}
        train = sorted(sorted(train), key=lambda t: diff.get(t, 3))[:5]
        val = train[:2]
        budget, minibatch = (a.budget if a.budget != 300 else 8), 2
    lib.assert_not_eval_tiers(train + val)
    out = Path(a.out) if a.out else lib.ROOT / "build" / "gepa" / time.strftime("run_%m%d_%H%M")
    if not out.is_absolute():
        out = lib.ROOT / out
    out.mkdir(parents=True, exist_ok=True)
    seed_text = lib.load_seed(a.seed_file)
    run = Run(out, seed_text, a.concurrency, a.max_hours)
    if len(lib.assemble(seed_text)) > lib.MAX_PROMPT_CHARS:
        sys.exit("seed prompt already too long")
    limit = lib.MAX_PROMPT_CHARS - len(lib.fixed_block()) - 2
    run.log(f"out={out} train={len(train)} val={len(val)} budget={budget} minibatch={minibatch} dry_run={a.dry_run} "
            f"seed_chars={len(seed_text)} candidate_limit={limit}")
    (out / "split.json").write_text(json.dumps({"info": info, "train": train, "val": val}, indent=1))
    (out / "seed.candidate.md").write_text(seed_text)

    os.environ.setdefault("OLLAMA_API_BASE", "https://ollama.com")  # key comes from OLLAMA_API_KEY (never printed)
    kw = {"temperature": 0.7, "max_tokens": a.reflection_max_tokens}
    if a.reflection_effort:
        kw["reasoning_effort"] = a.reflection_effort
    rlm_inner = make_litellm_lm(a.reflection_model, **kw)

    def rlm(prompt):  # thin wrapper: logs every reflection call (prompt + answer) to disk
        n = len(list(out.glob("reflection_*.md"))) + 1
        t = time.time()
        ans = rlm_inner(prompt)
        (out / f"reflection_{n:03d}.md").write_text(
            f"# PROMPT\n\n{prompt if isinstance(prompt, str) else json.dumps(prompt, indent=1)}\n\n# ANSWER\n\n{ans}\n")
        run.log(f"[reflection {n}] {len(ans or '')} chars answer in {time.time() - t:.0f}s")
        return ans

    cfg = GEPAConfig(
        engine=EngineConfig(run_dir=str(out / "gepa"), seed=a.seed, max_metric_calls=budget, raise_on_exception=False,
                            use_cloudpickle=False, parallel=False, cache_evaluation=False,
                            acceptance_criterion=a.acceptance, display_progress_bar=False),
        reflection=ReflectionConfig(reflection_lm=rlm, reflection_minibatch_size=minibatch),
        stop_callbacks=[run],
    )
    result = optimize_anything(
        seed_candidate=seed_text,
        batch_evaluator=run.batch_evaluator,
        dataset=train, valset=val,
        objective=OBJECTIVE,
        background=BACKGROUND.format(limit=limit, block=lib.fixed_block()),
        config=cfg,
    )

    best = result.best_candidate
    best_text = best if isinstance(best, str) else next(iter(best.values()))
    best_full = lib.assemble(lib.strip_block(best_text))
    (out / "best_system.md").write_text(best_full)
    summary = {"best_idx": result.best_idx, "val_aggregate_scores": result.val_aggregate_scores,
               "parents": result.parents, "total_metric_calls": result.total_metric_calls,
               "candidates": [(c if isinstance(c, str) else next(iter(c.values())))[:80] for c in result.candidates],
               "wall_min": round((time.time() - run.t0) / 60, 1), "train": train, "val": val}
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    ok, why = lib.run_check_bundle(lib.stage_bundle(out / "stage" / "best", best_full))
    run.log(f"DONE best_idx={result.best_idx} val_scores={result.val_aggregate_scores} metric_calls="
            f"{result.total_metric_calls} wall={summary['wall_min']} min; best_system.md check_bundle="
            f"{'OK' if ok else 'FAIL ' + why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
