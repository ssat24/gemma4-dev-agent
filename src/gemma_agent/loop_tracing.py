"""Run log + Langfuse tracing for notebooks/03-fast-loop.py.

Run = one agent run. `events` = every step in order (config, system prompt, tools, turns, tool calls, grade),
saved to run_log.json. The same run goes to Langfuse as one trace when LANGFUSE_* keys are set (off on Kaggle).
"""

import contextlib
import json
import os
import re
import time
from dataclasses import dataclass, field

from gemma_agent import loop_config as cfg


class NoTrace:
    """Stands in for a Langfuse observation when tracing is off, so callers need no `if`s."""
    trace_id = None

    def start_observation(self, **kw):
        return self

    def update(self, **kw):
        return self

    def end(self, **kw):
        return self

    def score_trace(self, **kw):
        pass


def langfuse_client():
    if cfg.ON_KAGGLE or not os.environ.get("LANGFUSE_SECRET_KEY"):   # Kaggle kernel has no internet
        return None
    from langfuse import Langfuse
    lf = Langfuse(release=cfg.WORKFLOW_VERSION, environment="development")
    if not lf.auth_check():
        print("langfuse: auth failed, tracing off")
        return None
    return lf


LF = langfuse_client()
print("langfuse:", "on" if LF else "off")


@dataclass
class Run:
    task: str
    versions: dict
    events: list = field(default_factory=list)
    root: object = field(default_factory=NoTrace)

    def start(self, issue, metadata):
        with self.context():
            if LF:
                self.root = LF.start_observation(name="solve-issue", as_type="agent", input=issue,
                                                 metadata=metadata)
        return self

    def context(self):
        """Trace-wide attributes for every observation created inside. Session = task: runs of one task group."""
        if not LF:
            return contextlib.nullcontext()
        from langfuse import propagate_attributes
        v = self.versions
        return propagate_attributes(session_id=self.task, version=f"prompt-{v['prompt']}_tools-{v['tools']}",
                                    tags=[self.task, "kaggle" if cfg.ON_KAGGLE else "ollama", v["workflow"],
                                          f"difficulty:{cfg.DIFFICULTY}"],
                                    trace_name="solve-issue")

    def log(self, kind, **kw):
        self.events.append({"t": round(time.time(), 3), "kind": kind, **kw})

    def child(self, **kw):
        return self.root.start_observation(**kw)

    @property
    def url(self):
        return LF.get_trace_url(trace_id=self.root.trace_id) if LF else None

    def save(self):
        (cfg.WORK / "run_log.json").write_text(json.dumps(self.events, indent=1, default=str))

    def finish(self, output, scores, comment=""):
        """End the trace (no loop re-run after this), add scores, save the log, send everything now.
        scores: {name: value}. bool → BOOLEAN score, number → NUMERIC. Names are stable: dashboards use them."""
        self.root.update(output=output).end()
        for name, value in scores.items():
            self.root.score_trace(name=name, value=float(value), comment=comment,
                                  data_type="BOOLEAN" if isinstance(value, bool) else "NUMERIC")
        self.log("scores", **scores)
        self.save()
        if LF:
            LF.flush()


def usage_of(resp):
    """OpenAI usage → Langfuse usage_details keys."""
    u = resp.usage
    if not u:
        return {}
    usage = {"input": u.prompt_tokens, "output": u.completion_tokens}
    reasoning = getattr(getattr(u, "completion_tokens_details", None), "reasoning_tokens", None)
    if reasoning:
        usage["output_reasoning"] = reasoning
    return usage


def cost_of(usage):
    """USD from cfg.PRICE_PER_M. None when no price is set, so a Langfuse model price (if defined) applies."""
    if not any(cfg.PRICE_PER_M.values()):
        return None
    return {k: usage.get(k, 0) * cfg.PRICE_PER_M[k] / 1e6 for k in ("input", "output")}


def token_summary(events):
    """Tokens from the local log (works offline). Input repeats the whole history every turn."""
    turns = [e["usage"] for e in events if e["kind"] == "llm_turn" and e.get("usage")]
    total = {k: sum(u.get(k, 0) for u in turns) for k in ("input", "output")}
    peak = max((u.get("input", 0) for u in turns), default=0)
    return {**total, "turns": len(turns), "peak_input": peak, "peak_vs_context": round(peak / cfg.CONTEXT_LIMIT, 2),
            "usd": sum(sum((cost_of(u) or {}).values()) for u in turns)}


def fetch_trace_cost(trace_id, turns, wait=60):
    """Cost + tokens as Langfuse computed them. Ingestion lags a few seconds: poll until all `turns` arrived."""
    if not LF:
        return None
    for _ in range(wait // 5):
        try:
            t = LF.api.trace.get(trace_id)
            gens = [o for o in t.observations if o.type == "GENERATION"]
            if len(gens) >= turns and t.output is not None:
                break
        except Exception:                             # 404 until ingested
            pass
        time.sleep(5)
    else:
        return None
    use = {k: sum((o.usage_details or {}).get(k, 0) for o in gens) for k in ("input", "output", "total")}
    return {"total_cost_usd": t.total_cost, **use, "generations": len(gens), "latency_s": t.latency,
            "release": t.release, "version": t.version}


def pytest_counts(output):
    """pytest summary '2 passed, 1 failed, 1 error' → {'passed': 2, 'failed': 1, 'errors': 1}. Missing = 0."""
    counts = {"passed": 0, "failed": 0, "errors": 0}
    for n, kind in re.findall(r"(\d+) (passed|failed|errors?)\b", output):
        counts["errors" if kind.startswith("error") else kind] = int(n)
    return counts
