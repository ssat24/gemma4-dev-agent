"""Leaky agent messages per 100 LLM calls from a results dir. usage: leakcount.py <results_dir>...
Leaky = agent step message/thought text containing `call:` or `<tool_call|>` (same rule for old and shim runs)."""
import json, sys, pathlib
for d in sys.argv[1:]:
    calls = leaky = steps = 0
    for p in sorted(pathlib.Path(d, "traces").glob("trace_*.json")):
        for s in json.load(open(p))["steps"]:
            if s.get("source") != "agent":
                continue
            steps += 1
            calls += int(s.get("llm_call_count") or 1)
            txt = s.get("message") or ""
            if isinstance(txt, list):
                txt = json.dumps(txt)
            if "call:" in txt or "<tool_call|>" in txt or "<|tool_call>" in txt:
                leaky += 1
    print(f"{d}: agent_steps={steps} llm_calls={calls} leaky={leaky} per100={100*leaky/max(calls,1):.1f}")
