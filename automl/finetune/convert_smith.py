"""SWE-smith "tool" trajectories -> Gemma 4 SFT segments in OUR 6-tool format.

Run: uv run --with pyarrow python -I automl/finetune/convert_smith.py [--max-chars 28000] [--limit N]
In:  data/finetune_external/swe_smith_tool/*.parquet, data/finetune_external/nexaaii_adapter/train_sample.jsonl
     (format reference only: tool declarations are copied from it), automl/versions/v000/bundle/prompts/system.md
Out: build/finetune/sft_smith.jsonl   one row = {id, repo, segments:[{text, train}]}
Rules: resolved only, leak guard from audit.py (no task id / repo / patch-line overlap),
       one tool call per assistant turn, every call mappable to run_command/read_file/edit_file/write_file/submit_patch.
Gemma 4 format (copied from nexaaii sample): whole agent loop sits in ONE model turn,
  <|channel>thought\n...\n<channel|> then <|tool_call>call:NAME{k:v,...}<tool_call|> then <|tool_response>response:NAME{value:<|"|>..<|"|>}<tool_response|>.
Tool-call args are sorted alphabetically (matches the chat template).
Masking: segments with train=false = system/user/tool responses. Training notebook builds labels from them.
Known gaps (v1): thought text is SWE-smith narration, not true model reasoning; read_file output keeps `cat -n` style.
"""
import argparse
import glob
import importlib.util
import json
import os
import re
import sys

import pyarrow.parquet as pq

ROOT = os.getcwd()
Q = '<|"|>'
OBS_CAP = 2000  # chars per tool response (head+tail)


def load_audit():
    spec = importlib.util.spec_from_file_location("audit", os.path.join(ROOT, "automl/finetune/audit.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def tool_block():
    t = json.loads(open(os.path.join(ROOT, "data/finetune_external/nexaaii_adapter/train_sample.jsonl")).readline())["text"]
    a = t.find("<|tool>")
    b = t.rfind("<tool|>") + len("<tool|>")
    return t[a:b]


def fmt_val(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    return f"{Q}{v}{Q}"


def tool_call(name, args):
    body = ",".join(f"{k}:{fmt_val(args[k])}" for k in sorted(args))
    return f"<|tool_call>call:{name}{{{body}}}<tool_call|>"


def tool_resp(name, text):
    return f"<|tool_response>response:{name}{{value:{Q}{text}{Q}}}<tool_response|>"


def cap(s, n=OBS_CAP):
    if len(s) <= n:
        return s
    h = n * 2 // 3
    return s[:h] + f"\n...[{len(s) - n} chars truncated]...\n" + s[-(n - h):]


def rel(p):
    p = p.replace("/testbed", "/workspace")
    return p[len("/workspace/"):] if p.startswith("/workspace/") else p


def fix_paths(s):
    return s.replace("/testbed", "/workspace")


def obs_text(m):
    c = m.get("content")
    if isinstance(c, list):
        c = "".join(x.get("text", "") for x in c if isinstance(x, dict))
    c = (c or "").replace("\r\n", "\n")
    if c.startswith("OBSERVATION:\n"):
        c = c[len("OBSERVATION:\n"):]
    c = re.sub(r"<NOTE>.*?</NOTE>\n?", "", c, flags=re.S)
    return fix_paths(c)


def map_call(fn):
    """-> (name, args) in our toolset, or None if unmappable."""
    name = fn.get("name")
    try:
        a = json.loads(fn.get("arguments") or "{}")
    except Exception:
        return None
    if name == "bash":
        if not a.get("command"):
            return None
        return "run_command", {"command": fix_paths(a["command"])}
    if name == "submit":
        return "submit_patch", {}
    if name == "str_replace_editor":
        c = a.get("command")
        p = a.get("path")
        if not p:
            return None
        if c == "view":
            args = {"filepath": rel(p)}
            vr = a.get("view_range")
            if isinstance(vr, list) and len(vr) == 2 and all(isinstance(x, int) for x in vr):
                args["start_line"] = vr[0]
                args["end_line"] = vr[1] if vr[1] != -1 else vr[0] + 149
            else:
                args["start_line"], args["end_line"] = 1, 150
            if args["end_line"] - args["start_line"] > 149:
                args["end_line"] = args["start_line"] + 149
            return "read_file", args
        if c == "str_replace":
            if a.get("old_str") is None:
                return None
            return "edit_file", {"filepath": rel(p), "old_string": a["old_str"], "new_string": a.get("new_str") or ""}
        if c == "create":
            if a.get("file_text") is None:
                return None
            return "write_file", {"filepath": rel(p), "content": a["file_text"]}
    return None


def pr_text(msgs):
    for m in msgs:
        if m.get("role") == "user":
            c = m["content"]
            if isinstance(c, list):
                c = "".join(x.get("text", "") for x in c if isinstance(x, dict))
            mm = re.search(r"<pr_description>\s*(.*?)\s*</pr_description>", c, re.S)
            return mm.group(1) if mm else None
    return None


FUNC_RE = re.compile(r"<function=([\w\-]+)>(.*?)</function>", re.S)
PARAM_RE = re.compile(r"<parameter=([\w\-]+)>(.*?)</parameter>", re.S)


def parse_xml_call(content):
    """Assistant text with <function=NAME><parameter=K>V</parameter></function> -> (thought, fn dict) or None."""
    ms = list(FUNC_RE.finditer(content))
    if len(ms) != 1:
        return None
    m = ms[0]
    a = {}
    for k, v in PARAM_RE.findall(m.group(2)):
        a[k] = v.strip("\n") if k in ("old_str", "new_str", "file_text") else v.strip()
    if "view_range" in a:
        try:
            a["view_range"] = json.loads(a["view_range"])
        except Exception:
            return None
    return content[:m.start()].strip(), {"name": m.group(1), "arguments": json.dumps(a)}


def convert(row, au, sys_prompt, tools):
    iid = row["instance_id"]
    msgs = json.loads(row["messages"])
    pr = pr_text(msgs)
    if not pr:
        return None
    repo = au.smith_repo(iid)
    segs = []
    user = (f"You are evaluating a software engineering task for repository {repo}.\n\n"
            f"Problem Statement:\n{fix_paths(pr)}\n\n## Execution Environment Rules\n"
            "- File view limit: 150 lines per read_file call\n"
            "- Environment is offline. All dependencies are pre-installed.")
    segs.append({"text": f"<bos><|turn>system\n<|think|>\n{sys_prompt}{tools}<turn|>\n<|turn>user\n{user}<turn|>\n<|turn>model\n",
                 "train": False})
    n_calls = 0
    pending = None  # tool name awaiting its response
    submitted = False
    for m in msgs[2:]:
        r = m.get("role")
        if r == "assistant":
            tcs = m.get("tool_calls") or []
            if tcs:
                if len(tcs) != 1:
                    return None
                fn = tcs[0]["function"]
                thought = (m.get("thought") or m.get("content") or "").strip()
            else:
                px = parse_xml_call(m["content"] if isinstance(m.get("content"), str) else "")
                if not px:
                    return None
                thought, fn = px
            mc = map_call(fn)
            if not mc:
                return None
            name, args = mc
            if not thought:
                thought = "Next step."
            segs.append({"text": f"<|channel>thought\n{fix_paths(thought)}\n<channel|>{tool_call(name, args)}", "train": True})
            pending = name
            n_calls += 1
            if name == "submit_patch":
                submitted = True
                break  # SWE-smith submits twice (review round): stop at the first
        elif r == "tool" or (r == "user" and pending is not None):
            if pending is None:
                return None
            o = obs_text(m)
            if o.startswith("Here's the files and directories up to"):
                return None  # directory view: no equivalent in our tools
            segs.append({"text": tool_resp(pending, cap(o)), "train": False})
            pending = None
        else:
            return None
    if not submitted:
        return None
    # SWE-smith 'submit' has no tool response: add ours + short final answer.
    if pending == "submit_patch":
        segs.append({"text": tool_resp("submit_patch", json.dumps({"status": "ok", "patch_size": len(row.get("patch") or ""), "files_changed": 1})),
                     "train": False})
    segs.append({"text": f"<|channel>thought\nPatch submitted.\n<channel|>Submitted patch for {repo}.<turn|>\n", "train": True})
    return {"id": row["traj_id"] if row.get("traj_id") else iid, "repo": repo, "n_calls": n_calls, "segments": segs}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-chars", type=int, default=28000)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default="build/finetune/sft_smith.jsonl")
    a = ap.parse_args()
    au = load_audit()
    sys_prompt = open(os.path.join(ROOT, "automl/versions/v000/bundle/prompts/system.md")).read().rstrip() + "\n"
    tools = tool_block()
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    stats = dict(rows=0, resolved=0, leak=0, convert_fail=0, too_long=0, kept=0)
    with open(a.out, "w") as out:
        for f in sorted(glob.glob("data/finetune_external/swe_smith_tool/tool-*.parquet")):
            pf = pq.ParquetFile(f)
            for rg in range(pf.num_row_groups):
                for row in pf.read_row_group(rg).to_pylist():
                    stats["rows"] += 1
                    if not row["resolved"]:
                        continue
                    stats["resolved"] += 1
                    iid = row["instance_id"]
                    repo = au.smith_repo(iid)
                    exact, name = au.repo_flags(repo)
                    _, _, texts, _ = au.smith_row(row)
                    if iid in au.TASK_IDS or exact or name or au.leak_line_hit(texts):
                        stats["leak"] += 1
                        continue
                    r = convert(row, au, sys_prompt, tools)
                    if not r:
                        stats["convert_fail"] += 1
                        continue
                    n = sum(len(s["text"]) for s in r["segments"])
                    if n > a.max_chars:
                        stats["too_long"] += 1
                        continue
                    r["chars"] = n
                    out.write(json.dumps(r, ensure_ascii=False) + "\n")
                    stats["kept"] += 1
                    if a.limit and stats["kept"] >= a.limit:
                        print(stats)
                        return
            print(os.path.basename(f), stats, flush=True)
    print("DONE", stats)


if __name__ == "__main__":
    main()
