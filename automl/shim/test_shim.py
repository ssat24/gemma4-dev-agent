"""Offline test: fake Ollama upstream + shim. Run: .venv/bin/python -I automl/shim/test_shim.py"""
import json, os, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
import httpx

SEEN = []
class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append(body)
        n = len(SEEN)
        if n == 1:
            msg = {"role": "assistant", "content": "", "thinking": "need time",
                   "tool_calls": [{"function": {"name": "get_time", "arguments": {"tz": "UTC"}}}]}
        elif n == 2:
            msg = {"role": "assistant", "content": 'ok call:get_time{tz:<|"|>UTC<|"|>,n:3,flag:true}<tool_call|> done'}
        else:
            msg = {"role": "assistant", "content": "It is 12:00."}
        out = json.dumps({"message": msg, "done_reason": "stop", "prompt_eval_count": 10, "eval_count": 5}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)

HTTPServer.allow_reuse_address = True
fake = HTTPServer(("127.0.0.1", 11601), Fake)
threading.Thread(target=fake.serve_forever, daemon=True).start()
here = os.path.dirname(os.path.abspath(__file__))
env = {**os.environ, "SHIM_UPSTREAM_KEY": "dummy"}
sh = subprocess.Popen([sys.executable, "-I", f"{here}/shim.py", "--port", "11602", "--upstream", "http://127.0.0.1:11601",
                       "--log", "/tmp/shim_test.log", "--recover-leaks"], env=env)
time.sleep(1.5)
U = "http://127.0.0.1:11602/v1/chat/completions"
tools = [{"type": "function", "function": {"name": "get_time", "description": "t", "parameters": {"type": "object", "properties": {"tz": {"type": "string"}}}}}]
msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "time?"}]
r1 = httpx.post(U, json={"model": "gemma4:31b", "messages": msgs, "tools": tools, "reasoning_effort": "low", "temperature": 0.5, "max_tokens": 99}).json()
m1 = r1["choices"][0]["message"]
print("TURN1 resp:", json.dumps(r1["choices"][0]), r1["usage"])
assert m1["tool_calls"][0]["function"]["arguments"] == '{"tz": "UTC"}' and r1["choices"][0]["finish_reason"] == "tool_calls"
msgs += [m1, {"role": "tool", "tool_call_id": m1["tool_calls"][0]["id"], "content": "12:00"}]
r2 = httpx.post(U, json={"model": "gemma4:31b", "messages": msgs, "tools": tools, "reasoning_effort": "low"}).json()
m2 = r2["choices"][0]["message"]
print("TURN2 resp (leak recovered):", json.dumps(r2["choices"][0]))
assert m2["tool_calls"][0]["function"]["arguments"] == '{"tz": "UTC", "n": 3, "flag": true}', m2
msgs += [{"role": "assistant", "content": m2["content"], "tool_calls": m2["tool_calls"]},
         {"role": "tool", "tool_call_id": m2["tool_calls"][0]["id"], "content": "13:00"}]
r3 = httpx.post(U, json={"model": "gemma4:31b", "messages": msgs, "tools": tools, "stream": True}).text
print("TURN3 SSE:", r3[:300].replace("\n", "|"))
print("\n=== upstream request #3 (what shim sent) ===")
print(json.dumps(SEEN[2], indent=1))
print("=== upstream request #1 options/think ===", SEEN[0].get("options"), SEEN[0].get("think"))
t = SEEN[2]["messages"]
assert t[2]["tool_calls"][0]["function"]["arguments"] == {"tz": "UTC"} and t[2]["thinking"] == "need time"
assert t[3] == {"role": "tool", "content": "12:00", "tool_name": "get_time"}
assert SEEN[0]["options"] == {"temperature": 0.5, "num_predict": 99} and SEEN[0]["think"] is True
print("ALL OK")
sh.terminate()
