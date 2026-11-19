#!/usr/bin/env python3
"""LOCAL ONLY OpenAI-compatible shim in front of Ollama Cloud native /api/chat.

Why: LiteLLM 1.83 `ollama_chat/` drops assistant `tool_calls` from history and loses tool_call_id/name on tool
messages (see README.md). This shim keeps them, so Gemma 4 sees a proper tool conversation.

Key: read from env OLLAMA_API_KEY (or SHIM_UPSTREAM_KEY). Never logged. Stdlib + httpx only.
Run: .venv/bin/python -I automl/shim/shim.py [--port 11500] [--recover-leaks]
"""
import argparse
import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

ARGS = None
LOG_LOCK = threading.Lock()
COUNTER_LOCK = threading.Lock()
COUNTERS = {"requests": 0, "leaks": 0, "recovered": 0, "history_tc": 0, "retries": 0, "errors": 0}
CALL_N = [0]
LEAK_RE = re.compile(r"call:\s*[\w.\-]+\s*\{|<tool_call\|>|<\|tool_call>|\\<tool_call\|>")


# ---------- request translation ----------
def _text(content):
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type", "text") == "text")
    return str(content)


def _args_dict(a):
    if isinstance(a, dict):
        return a
    if not a:
        return {}
    try:
        v = json.loads(a)
        return v if isinstance(v, dict) else {"value": v}
    except Exception:
        return {"_raw": a}


def to_ollama(req):
    id2name = {}
    msgs = []
    for m in req.get("messages", []):
        role = m.get("role")
        if role == "developer":
            role = "system"
        out = {"role": role, "content": _text(m.get("content"))}
        tcs = m.get("tool_calls")
        if role == "assistant" and tcs:
            conv = []
            for tc in tcs:
                fn = tc.get("function", {})
                name = fn.get("name") or ""
                if tc.get("id"):
                    id2name[tc["id"]] = name
                conv.append({"function": {"name": name, "arguments": _args_dict(fn.get("arguments"))}})
            out["tool_calls"] = conv
            # thinking is kept only on turns that carry tool_calls (Ollama docs: pass it back with the call)
            th = m.get("reasoning_content") or m.get("thinking")
            if th:
                out["thinking"] = th
        elif role == "tool":
            out["tool_name"] = id2name.get(m.get("tool_call_id")) or m.get("name") or ""
            if not out["tool_name"]:
                del out["tool_name"]
        msgs.append(out)
    body = {"model": req.get("model", "gemma4:31b"), "messages": msgs, "stream": False}
    if req.get("tools"):
        body["tools"] = req["tools"]
    eff = req.get("reasoning_effort")
    if eff is not None:
        # Gemma 4 on Ollama: boolean think (levels are for gpt-oss). SHIM_THINK_LEVELS=1 passes the level through.
        if ARGS and ARGS.think_levels and eff in ("low", "medium", "high"):
            body["think"] = eff
        else:
            body["think"] = eff in ("low", "medium", "high", True)
    elif ARGS and ARGS.default_think:
        body["think"] = True
    opt = {}
    for src, dst in (("temperature", "temperature"), ("top_p", "top_p"), ("top_k", "top_k"),
                     ("presence_penalty", "presence_penalty"), ("frequency_penalty", "frequency_penalty"),
                     ("seed", "seed")):
        if req.get(src) is not None:
            opt[dst] = req[src]
    mt = req.get("max_completion_tokens") or req.get("max_tokens")
    if mt:
        opt["num_predict"] = mt
    stop = req.get("stop")
    if stop:
        opt["stop"] = [stop] if isinstance(stop, str) else stop
    if opt:
        body["options"] = opt
    return body


# ---------- leak recovery (OFF by default) ----------
Q = '<|"|>'


class _P:
    def __init__(self, s):
        self.s, self.i = s, 0

    def ws(self):
        while self.i < len(self.s) and self.s[self.i] in " \n\t\r":
            self.i += 1

    def value(self):
        self.ws()
        s = self.s
        if s.startswith(Q, self.i):
            j = s.index(Q, self.i + len(Q))
            v = s[self.i + len(Q):j]
            self.i = j + len(Q)
            return v
        if s[self.i] == "{":
            return self.obj()
        if s[self.i] == "[":
            self.i += 1
            arr = []
            while True:
                self.ws()
                if s[self.i] == "]":
                    self.i += 1
                    return arr
                arr.append(self.value())
                self.ws()
                if s[self.i] == ",":
                    self.i += 1
        m = re.compile(r"[^,}\]\s]+").match(s, self.i)
        tok = m.group(0)
        self.i = m.end()
        if tok in ("true", "false", "null"):
            return {"true": True, "false": False, "null": None}[tok]
        try:
            return int(tok)
        except ValueError:
            try:
                return float(tok)
            except ValueError:
                return tok

    def obj(self):
        assert self.s[self.i] == "{"
        self.i += 1
        d = {}
        while True:
            self.ws()
            if self.s[self.i] == "}":
                self.i += 1
                return d
            m = re.compile(r'[\w.\-]+|"[^"]*"').match(self.s, self.i)
            key = m.group(0).strip('"')
            self.i = m.end()
            self.ws()
            assert self.s[self.i] == ":"
            self.i += 1
            d[key] = self.value()
            self.ws()
            if self.s[self.i] == ",":
                self.i += 1


CALL_RE = re.compile(r"(?:\\?<\|tool_call>)?\s*call:\s*([\w.\-]+)\s*(?=\{)")


def recover_calls(content):
    """Parse `call:name{k:<|"|>v<|"|>}` text calls. Returns (calls, cleaned_content)."""
    calls, spans, pos = [], [], 0
    while True:
        m = CALL_RE.search(content, pos)
        if not m:
            break
        p = _P(content)
        p.i = m.end()
        try:
            args = p.obj()
        except Exception:
            pos = m.end()
            continue
        end = p.i
        mm = re.compile(r"\s*\\?<tool_call\|>").match(content, end)
        if mm:
            end = mm.end()
        calls.append({"function": {"name": m.group(1), "arguments": args}})
        spans.append((m.start(), end))
        pos = end
    if not calls:
        return [], content
    out, last = [], 0
    for a, b in spans:
        out.append(content[last:a])
        last = b
    out.append(content[last:])
    cleaned = re.sub(r"\\?<tool_call\|>|\\?<\|tool_call>", "", "".join(out)).strip()
    return calls, cleaned


# ---------- response translation ----------
def to_openai(req, up):
    msg = up.get("message") or {}
    content = msg.get("content") or ""
    calls = msg.get("tool_calls") or []
    leaked = bool(LEAK_RE.search(content)) and not calls
    recovered = 0
    if not calls and ARGS and ARGS.recover_leaks and leaked:
        calls, content = recover_calls(content)
        recovered = len(calls)
    tcs = []
    for c in calls:
        fn = c.get("function", {})
        with COUNTER_LOCK:
            CALL_N[0] += 1
            n = CALL_N[0]
        a = fn.get("arguments", {})
        tcs.append({"id": f"call_{n}", "type": "function",
                    "function": {"name": fn.get("name", ""), "arguments": a if isinstance(a, str) else json.dumps(a)}})
    message = {"role": "assistant", "content": content}
    if msg.get("thinking"):
        message["reasoning_content"] = msg["thinking"]
    if tcs:
        message["tool_calls"] = tcs
    fr = "tool_calls" if tcs else ("length" if up.get("done_reason") == "length" else "stop")
    pt, ct = up.get("prompt_eval_count") or 0, up.get("eval_count") or 0
    resp = {"id": f"chatcmpl-shim-{int(time.time()*1000)}", "object": "chat.completion", "created": int(time.time()),
            "model": req.get("model", ""), "choices": [{"index": 0, "message": message, "finish_reason": fr}],
            "usage": {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": pt + ct}}
    return resp, leaked, recovered


def sse(resp):
    ch = resp["choices"][0]
    m = ch["message"]
    delta = {"role": "assistant", "content": m.get("content", "")}
    if m.get("reasoning_content"):
        delta["reasoning_content"] = m["reasoning_content"]
    if m.get("tool_calls"):
        delta["tool_calls"] = [{"index": i, **tc} for i, tc in enumerate(m["tool_calls"])]
    base = {"id": resp["id"], "object": "chat.completion.chunk", "created": resp["created"], "model": resp["model"]}
    c1 = {**base, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]}
    c2 = {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": ch["finish_reason"]}], "usage": resp["usage"]}
    return f"data: {json.dumps(c1)}\n\ndata: {json.dumps(c2)}\n\ndata: [DONE]\n\n".encode()


# ---------- upstream ----------
def call_upstream(body, key):
    url = ARGS.upstream.rstrip("/") + "/api/chat"
    hdr = {"Authorization": f"Bearer {key}"} if key else {}
    last = None
    for attempt in range(ARGS.retries + 1):
        try:
            r = httpx.post(url, json=body, headers=hdr, timeout=ARGS.timeout)
            if r.status_code == 429 or r.status_code >= 500:
                last = (r.status_code, r.text[:500])
            else:
                return r.status_code, r.text
        except httpx.HTTPError as e:
            last = (599, f"{type(e).__name__}: {e}")
        with COUNTER_LOCK:
            COUNTERS["retries"] += 1
        time.sleep(min(2 ** attempt, 30))
    return last


def log(rec):
    p = Path(ARGS.log)
    p.parent.mkdir(parents=True, exist_ok=True)
    with LOG_LOCK, p.open("a") as f:
        f.write(json.dumps(rec) + "\n")


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, data, ctype="application/json"):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.rstrip("/") in ("/health", "/v1/models"):
            self._send(200, {"ok": True, "object": "list", "data": [{"id": "gemma4:31b", "object": "model"}],
                             "counters": COUNTERS})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self.path.rstrip("/").endswith("/chat/completions"):
            return self._send(404, {"error": "not found"})
        t0 = time.time()
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            body = to_ollama(req)
            code, text = call_upstream(body, ARGS.key)
            if code != 200:
                with COUNTER_LOCK:
                    COUNTERS["errors"] += 1
                log({"t": round(t0), "err": code, "n_messages": len(body["messages"])})
                return self._send(code if code < 600 else 502, {"error": {"message": text, "type": "upstream_error"}})
            resp, leaked, recovered = to_openai(req, json.loads(text))
            with COUNTER_LOCK:
                COUNTERS["requests"] += 1
                COUNTERS["leaks"] += int(leaked)
                COUNTERS["recovered"] += recovered
                hist = any(m.get("tool_calls") for m in body["messages"])
                COUNTERS["history_tc"] += int(hist)
            log({"t": round(t0), "n_messages": len(body["messages"]), "tool_calls_in_history": hist,
                 "think": body.get("think"), "native_tool_calls": len(resp["choices"][0]["message"].get("tool_calls", [])) - recovered,
                 "leaked_text": leaked, "recovered": recovered, "secs": round(time.time() - t0, 1),
                 "prompt_tokens": resp["usage"]["prompt_tokens"], "completion_tokens": resp["usage"]["completion_tokens"]})
            if recovered:
                print(f"[shim] recovered {recovered} leaked tool call(s) (total {COUNTERS['recovered']})", file=sys.stderr, flush=True)
            if req.get("stream"):
                self._send(200, sse(resp), "text/event-stream")
            else:
                self._send(200, resp)
        except Exception as e:  # never kill the server
            with COUNTER_LOCK:
                COUNTERS["errors"] += 1
            print(f"[shim] error: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
            self._send(500, {"error": {"message": f"{type(e).__name__}: {e}", "type": "shim_error"}})


def main():
    global ARGS
    import os
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=11500)
    ap.add_argument("--upstream", default="https://ollama.com")
    ap.add_argument("--log", default="build/shim/shim.log")
    ap.add_argument("--recover-leaks", action="store_true", help="EXPERIMENT: parse text-form tool calls (default OFF)")
    ap.add_argument("--think-levels", action="store_true", help="pass low/medium/high as think level instead of true")
    ap.add_argument("--default-think", action="store_true", help="think=true when the request has no reasoning_effort")
    ap.add_argument("--retries", type=int, default=6)
    ap.add_argument("--timeout", type=float, default=600)
    ARGS = ap.parse_args()
    ARGS.key = os.environ.get("SHIM_UPSTREAM_KEY") or os.environ.get("OLLAMA_API_KEY") or ""
    if not ARGS.key and "ollama.com" in ARGS.upstream:
        sys.exit("OLLAMA_API_KEY not set")
    srv = ThreadingHTTPServer(("127.0.0.1", ARGS.port), H)
    srv.daemon_threads = True
    print(f"[shim] listening 127.0.0.1:{ARGS.port} upstream={ARGS.upstream} recover_leaks={ARGS.recover_leaks} log={ARGS.log}",
          file=sys.stderr, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print(f"[shim] stop. counters={COUNTERS}", file=sys.stderr)


if __name__ == "__main__":
    main()
