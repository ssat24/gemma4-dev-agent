"""Real Ollama Cloud round trip through the shim (needs OLLAMA_API_KEY in env). Starts its own shim on 11603."""
import json, os, subprocess, sys, time
import httpx
here = os.path.dirname(os.path.abspath(__file__))
sh = subprocess.Popen([sys.executable, "-I", f"{here}/shim.py", "--port", "11603", "--log", "/tmp/shim_real.log"])
time.sleep(1.5)
U = "http://127.0.0.1:11603/v1/chat/completions"
tools = [{"type": "function", "function": {"name": "get_time", "description": "Get current time in a timezone",
          "parameters": {"type": "object", "properties": {"tz": {"type": "string"}}, "required": ["tz"]}}}]
msgs = [{"role": "user", "content": "What time is it in UTC? Use the get_time tool."}]
def go():
    r = httpx.post(U, json={"model": "gemma4:31b", "messages": msgs, "tools": tools, "reasoning_effort": "low"}, timeout=300)
    print(r.status_code); j = r.json(); print(json.dumps(j["choices"][0], indent=1)[:1500], j.get("usage")); return j["choices"][0]["message"]
try:
    m1 = go()
    assert m1.get("tool_calls"), "no native tool call"
    msgs.append(m1)
    msgs.append({"role": "tool", "tool_call_id": m1["tool_calls"][0]["id"], "content": "2026-11-14T12:00:00Z"})
    m2 = go()
    print("LEAK in turn2 content?", "call:" in (m2.get("content") or "") or "<tool_call|>" in (m2.get("content") or ""))
finally:
    sh.terminate()
