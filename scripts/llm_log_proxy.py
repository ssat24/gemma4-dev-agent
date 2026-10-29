#!/usr/bin/env python3
"""Logging pass-through proxy for an OpenAI-compatible endpoint (local debugging only).

Records every /chat/completions request (system + user messages, tools) and response
(content, reasoning, tool calls, usage) with timings to a JSONL file. The Authorization
header is forwarded but never logged.

Usage: llm_log_proxy.py --port 8099 --upstream https://ollama.com/v1 --out calls.jsonl
"""
import argparse, json, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOCK = threading.Lock()
COUNT = [0]


def parse_sse(raw: str) -> dict:
    """Rebuild a chat completion message from SSE chunks."""
    content, reasoning, calls, usage = [], [], {}, None
    for line in raw.splitlines():
        if not line.startswith("data:") or line.strip() == "data: [DONE]":
            continue
        try:
            ch = json.loads(line[5:])
        except ValueError:
            continue
        usage = ch.get("usage") or usage
        for c in ch.get("choices") or []:
            d = c.get("delta") or {}
            content.append(d.get("content") or "")
            reasoning.append(d.get("reasoning") or d.get("reasoning_content") or "")
            for tc in d.get("tool_calls") or []:
                cur = calls.setdefault(tc.get("index", 0), {"function": {"name": "", "arguments": ""}})
                f = tc.get("function") or {}
                cur["function"]["name"] += f.get("name") or ""
                cur["function"]["arguments"] += f.get("arguments") or ""
    msg = {"role": "assistant", "content": "".join(content), "reasoning": "".join(reasoning)}
    if calls:
        msg["tool_calls"] = [calls[k] for k in sorted(calls)]
    return {"choices": [{"message": msg}], "usage": usage}


def make_handler(upstream: str, out: str):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            t0 = time.time()
            req = urllib.request.Request(
                upstream.rstrip("/") + self.path.removeprefix("/v1"), data=body, method="POST",
                headers={"Content-Type": "application/json",
                         "Authorization": self.headers.get("Authorization", "")})
            try:
                with urllib.request.urlopen(req, timeout=900) as r:
                    status, data, ctype = r.status, r.read(), r.headers.get("Content-Type", "application/json")
            except urllib.error.HTTPError as e:
                status, data, ctype = e.code, e.read(), "application/json"
            except Exception as e:  # network error: report as 502
                status, data, ctype = 502, json.dumps({"error": str(e)}).encode(), "application/json"
            t1 = time.time()
            try:
                request = json.loads(body)
            except ValueError:
                request = {"raw": body.decode("utf-8", "replace")}
            text = data.decode("utf-8", "replace")
            try:
                response = parse_sse(text) if text.lstrip().startswith("data:") else json.loads(text)
            except ValueError:
                response = {"raw": text[:5000]}
            with LOCK:
                COUNT[0] += 1
                rec = {"i": COUNT[0], "path": self.path, "t_start": t0, "t_end": t1,
                       "latency_s": round(t1 - t0, 3), "status": status,
                       "request": request, "response": response}
                with open(out, "a") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # model listing etc.
            req = urllib.request.Request(upstream.rstrip("/") + self.path.removeprefix("/v1"),
                                         headers={"Authorization": self.headers.get("Authorization", "")})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    status, data = r.status, r.read()
            except urllib.error.HTTPError as e:
                status, data = e.code, e.read()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    return H


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8099)
    ap.add_argument("--upstream", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(a.upstream, a.out)).serve_forever()
