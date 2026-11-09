#!/usr/bin/env python3
"""Validate a Kaggle "Gemma 4 Developer Agent" submission bundle (declarative, stdlib + PyYAML).

Usage: check_bundle.py <bundle_dir> [--model ALIAS] [--allow-adapters] [--max-tool-calls 28]
                       [--max-time-minutes 8] [--program automl/program.md]
                       [--tasks tasks.jsonl] [--leak-min 30]
Exit: 0 all ok, 1 any FAIL, 2 usage error. Never prints gold-patch text.
"""
import argparse
import json
import os
import re
import sys

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT_NAMES = ("agent.yaml", "agent.yml", "root_agent.yaml", "root_agent.yml")
OK_EXT = {".yaml", ".yml", ".md", ".txt", ".py", ".json", ".safetensors"}
TEXT_EXT = {".md", ".txt", ".yaml", ".yml", ".py", ".json"}
MAX_FILES, MAX_BYTES, MAX_INCLUDE_DEPTH = 10000, 3 * 1024 ** 3, 10
MODELS = {"gemma-4-31b-it-qat-w4a16-ct", "gemma-4-12b-it-qat-w4a16-ct",
          "gemma-4-e4b-it-qat-w4a16-ct", "gemma-4-e2b-it-qat-w4a16-ct"}
PREFIXES = ("openai/", "google/", "hosted_vllm/", "custom/")
AGENT_CLASSES = {"LlmAgent", "SequentialAgent", "ParallelAgent", "LoopAgent"}
BUILTIN_TOOLS = {"run_command", "read_file", "edit_file", "write_file", "get_status", "submit_patch"}
BANNED_TOOLS = ("search_similar_code", "get_code_neighbors", "get_code_subgraph")
RULES_BEGIN, RULES_END = "<!-- FIXED_RULES:BEGIN", "<!-- FIXED_RULES:END -->"
PROMPT_EXT = {".md", ".txt", ".yaml", ".yml"}
AGENT_KEYS = {"model", "instruction", "tools", "sub_agents", "agent_class", "generate_content_config",
              "skills", "adapter"}
GEN_KEYS = {"temperature", "top_p", "top_k", "max_output_tokens", "presence_penalty", "frequency_penalty",
            "stop_sequences", "response_mime_type", "seed", "thinking_config"}
GEN_FORBIDDEN = ("tools", "system_instruction", "http_options", "safety_settings", "response_schema")
EVAL_KEYS = {"timeout_seconds", "max_tool_calls", "max_time_minutes", "max_turns"}
ADAPTER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*$")
DIFF_HEADERS = ("diff --git", "index ", "--- ", "+++ ", "@@")


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def inside(root_real, real):
    return real == root_real or real.startswith(root_real + os.sep)


# ---------------------------------------------------------------- yaml + !include
class IncludeError(Exception):
    pass


class BundleLoader(yaml.SafeLoader):
    cur_file = ""      # real path of file being parsed
    root_real = ""
    stack = ()


def _include(loader, node):
    if not isinstance(node, yaml.ScalarNode):
        raise IncludeError("!include needs a plain path")
    tag = loader.construct_scalar(node)
    rel = os.path.relpath(loader.cur_file, loader.root_real)
    where = "%s: !include %s" % (rel, tag)
    if not tag or "\x00" in tag or os.path.isabs(tag):
        raise IncludeError(where + ": empty, null byte or absolute path")
    target = os.path.realpath(os.path.join(os.path.dirname(loader.cur_file), tag))
    if not inside(loader.root_real, target):
        raise IncludeError(where + ": escapes bundle root")
    if not os.path.isfile(target):
        raise IncludeError(where + ": target missing or not a file")
    ext = os.path.splitext(target)[1].lower()
    try:
        if ext in (".md", ".txt"):
            with open(target, encoding="utf-8") as f:
                return f.read()
        if ext in (".yaml", ".yml"):
            return load_yaml(target, loader.root_real, loader.stack)
    except (UnicodeDecodeError, yaml.YAMLError):
        raise IncludeError(where + ": target unreadable or invalid")
    raise IncludeError(where + ": unsupported target extension")


BundleLoader.add_constructor("!include", _include)


def load_yaml(path, root_real, stack=()):
    real = os.path.realpath(path)
    if real in stack:
        raise IncludeError("include cycle at " + os.path.relpath(real, root_real))
    if len(stack) >= MAX_INCLUDE_DEPTH:
        raise IncludeError("include depth > %d at %s" % (MAX_INCLUDE_DEPTH, os.path.relpath(real, root_real)))
    with open(real, encoding="utf-8") as f:
        loader = BundleLoader(f.read())
    loader.cur_file, loader.root_real, loader.stack = real, root_real, stack + (real,)
    try:
        return loader.get_single_data()
    finally:
        loader.dispose()


def yaml_msg(e):
    mark = getattr(e, "problem_mark", None)
    line = " line %d" % (mark.line + 1) if mark else ""
    return (getattr(e, "problem", None) or type(e).__name__) + line


# ---------------------------------------------------------------- bundle scan
class Bundle:
    def __init__(self, root):
        self.root = root
        self.root_real = os.path.realpath(root)
        self.symlinks, self.bad_ext, self.bad_py, self.files = [], [], [], []
        self.size = 0
        for dp, dns, fns in os.walk(root):
            for dn in list(dns):
                if os.path.islink(os.path.join(dp, dn)):
                    self.symlinks.append(self.rel(os.path.join(dp, dn)))
                    dns.remove(dn)
            for fn in fns:
                full = os.path.join(dp, fn)
                r = self.rel(full)
                if os.path.islink(full):
                    self.symlinks.append(r)
                    continue
                self.files.append(r)
                self.size += os.lstat(full).st_size
                ext = os.path.splitext(fn)[1].lower()
                if ext not in OK_EXT:
                    self.bad_ext.append(r)
                elif ext == ".py":
                    p = r.split("/")
                    if not (len(p) >= 4 and p[0] == "skills" and p[2] == "scripts"):
                        self.bad_py.append(r)
        self.files.sort()
        self.yamls = {}      # rel -> parsed data
        self.yaml_errs, self.include_errs = [], []
        for r in self.files:
            if os.path.splitext(r)[1].lower() in (".yaml", ".yml"):
                try:
                    self.yamls[r] = load_yaml(os.path.join(root, r), self.root_real)
                except IncludeError as e:
                    self.include_errs.append(str(e))
                except yaml.YAMLError as e:
                    self.yaml_errs.append("%s: %s" % (r, yaml_msg(e)))
                except (UnicodeDecodeError, OSError):
                    self.yaml_errs.append("%s: unreadable" % r)
        self.agents = []     # (file_rel, label, dict)
        for r, data in self.yamls.items():
            if r.startswith("configs/") or os.path.basename(r) == "eval_config.yaml":
                continue
            if isinstance(data, dict) and AGENT_KEYS & data.keys():
                self._collect(r, r, data)

    def rel(self, full):
        return os.path.relpath(full, self.root).replace(os.sep, "/")

    def _collect(self, fr, label, d):
        self.agents.append((fr, label, d))
        subs = d.get("sub_agents")
        for i, s in enumerate(subs if isinstance(subs, list) else []):
            if isinstance(s, dict) and "config_path" not in s and AGENT_KEYS & s.keys():
                self._collect(fr, "%s:sub_agents[%d]" % (label, i), s)
        tools = d.get("tools")
        for i, t in enumerate(tools if isinstance(tools, list) else []):
            at = t.get("agent_tool") if isinstance(t, dict) else None
            if isinstance(at, dict) and "config_path" not in at and AGENT_KEYS & at.keys():
                self._collect(fr, "%s:tools[%d]" % (label, i), at)

    def resolve_ref(self, file_rel, ref):
        """config_path/skills ref -> real path inside root (root- or file-relative) or None."""
        if not isinstance(ref, str) or not ref or "\x00" in ref or os.path.isabs(ref):
            return None
        for base in (self.root, os.path.dirname(os.path.join(self.root, file_rel))):
            real = os.path.realpath(os.path.join(base, ref))
            if inside(self.root_real, real) and os.path.exists(real):
                return real
        return None


def shown(items, n=8):
    items = list(items)
    return ", ".join(items[:n]) + (" (+%d more)" % (len(items) - n) if len(items) > n else "")


# ---------------------------------------------------------------- checks (each returns failures)
def check_root_config(b, a):
    found = [n for n in ROOT_NAMES if os.path.isfile(os.path.join(b.root, n))]
    return [] if len(found) == 1 else ["expected exactly 1 root config, found %s" % (found or "none")]


def check_files(b, a):
    f = []
    if b.symlinks:
        f.append("symlinks: " + shown(b.symlinks))
    if b.bad_ext:
        f.append("bad extension: " + shown(b.bad_ext))
    if b.bad_py:
        f.append(".py outside skills/<name>/scripts/: " + shown(b.bad_py))
    if len(b.files) > MAX_FILES:
        f.append("%d files > %d" % (len(b.files), MAX_FILES))
    if b.size >= MAX_BYTES:
        f.append("size %d >= %d bytes" % (b.size, MAX_BYTES))
    return f


def check_yaml_parse(b, a):
    return b.yaml_errs


def check_includes(b, a):
    return b.include_errs


def check_model(b, a):
    seen = {}
    f = []
    for fr, label, d in b.agents:
        if "model" in d:
            m = d["model"]
            if not isinstance(m, str):
                f.append("%s: model not a string" % label)
                continue
            for p in PREFIXES:
                if m.startswith(p):
                    m = m[len(p):]
                    break
            seen.setdefault(m, []).append(label)
    if not seen:
        f.append("no model found")
    if len(seen) > 1:
        f.append("models differ: " + shown("%s in %s" % (m, ",".join(v)) for m, v in seen.items()))
    for m in seen:
        if m not in MODELS:
            f.append("model not allowed: " + m)
        elif m != a.model:
            f.append("model %s != --model %s" % (m, a.model))
    return f


def check_agents(b, a):
    f = []
    for fr, label, d in b.agents:
        cls = d.get("agent_class")
        if cls is not None and cls not in AGENT_CLASSES:
            f.append("%s: bad agent_class %r" % (label, cls))
        if cls == "LoopAgent":
            mi = d.get("max_iterations")
            if not (is_int(mi) and 1 <= mi <= 500):
                f.append("%s: LoopAgent max_iterations must be int 1..500" % label)
        tools = d.get("tools", [])
        if not isinstance(tools, list):
            f.append("%s: tools must be a list" % label)
            tools = []
        for t in tools:
            if isinstance(t, str):
                if t not in BUILTIN_TOOLS:
                    f.append("%s: unknown tool %s" % (label, t))
            elif isinstance(t, dict) and set(t) == {"agent_tool"} and isinstance(t["agent_tool"], dict):
                at = t["agent_tool"]
                if "config_path" in at:
                    if not set(at) <= {"config_path", "skip_summarization"}:
                        f.append("%s: agent_tool unknown keys" % label)
                    f += _ref(b, fr, label, "agent_tool config_path", at["config_path"])
                elif not AGENT_KEYS & at.keys():
                    f.append("%s: agent_tool needs config_path" % label)
                if "skip_summarization" in at and not isinstance(at["skip_summarization"], bool):
                    f.append("%s: skip_summarization must be bool" % label)
            else:
                f.append("%s: invalid tools entry" % label)
        subs = d.get("sub_agents", [])
        if not isinstance(subs, list):
            f.append("%s: sub_agents must be a list" % label)
            subs = []
        for s in subs:
            if not isinstance(s, dict):
                f.append("%s: sub_agents entry not a mapping" % label)
            elif "config_path" in s:
                f += _ref(b, fr, label, "sub_agents config_path", s["config_path"])
        sk = d.get("skills", [])
        for s in sk if isinstance(sk, list) else [None]:
            real = b.resolve_ref(fr, s)
            if not (real and os.path.isdir(real) and os.path.isfile(os.path.join(real, "SKILL.md"))):
                f.append("%s: bad skills entry %r (need dir with SKILL.md inside bundle)" % (label, s))
    return f


def _ref(b, fr, label, what, ref):
    real = b.resolve_ref(fr, ref)
    if not (real and os.path.isfile(real)):
        return ["%s: %s %r missing or outside bundle" % (label, what, ref)]
    return []


def check_skills(b, a):
    f = []
    sdir = os.path.join(b.root, "skills")
    if not os.path.isdir(sdir):
        return f
    for name in sorted(os.listdir(sdir)):
        d = os.path.join(sdir, name)
        if not os.path.isdir(d) or os.path.islink(d):
            continue
        md = os.path.join(d, "SKILL.md")
        try:
            with open(md, encoding="utf-8") as fh:
                lines = fh.read().splitlines()
        except (OSError, UnicodeDecodeError):
            f.append("skills/%s: SKILL.md missing or unreadable" % name)
            continue
        end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
        if not lines or lines[0].strip() != "---" or end is None:
            f.append("skills/%s: SKILL.md lacks --- frontmatter" % name)
            continue
        try:
            fm = yaml.safe_load("\n".join(lines[1:end]))
        except yaml.YAMLError:
            fm = None
        if not isinstance(fm, dict) or fm.get("name") != name:
            f.append("skills/%s: frontmatter name must equal dir name" % name)
    return f


def check_gen_config(b, a):
    f = []
    for fr, label, d in b.agents:
        if "generate_content_config" not in d:
            continue
        g = d["generate_content_config"]
        if not isinstance(g, dict):
            f.append("%s: generate_content_config not a mapping" % label)
            continue
        f += ["%s: forbidden key %s" % (label, k) for k in GEN_FORBIDDEN if k in g]
        f += ["%s: unknown key %s" % (label, k) for k in g if k not in GEN_KEYS and k not in GEN_FORBIDDEN]
        mot, t, tp, tk = g.get("max_output_tokens"), g.get("temperature"), g.get("top_p"), g.get("top_k")
        if "max_output_tokens" in g and not (is_int(mot) and 1 <= mot <= 32768):
            f.append("%s: max_output_tokens must be int 1..32768" % label)
        if "temperature" in g and not (is_num(t) and t >= 0):
            f.append("%s: temperature must be >= 0" % label)
        if "top_p" in g and not (is_num(tp) and 0 <= tp <= 1):
            f.append("%s: top_p must be in [0,1]" % label)
        if "top_k" in g and not (is_int(tk) and tk >= 1):
            f.append("%s: top_k must be int >= 1" % label)
        if "thinking_config" in g:
            tc = g["thinking_config"]
            if not isinstance(tc, dict):
                f.append("%s: thinking_config not a mapping" % label)
                continue
            f += ["%s: thinking_config key %s not allowed" % (label, k)
                  for k in tc if k not in ("thinking_budget", "include_thoughts")]
            tb = tc.get("thinking_budget")
            if "thinking_budget" in tc and not (is_int(tb) and 0 <= tb <= 32768):
                f.append("%s: thinking_budget must be int 0..32768" % label)
            elif is_int(tb) and tb > 0 and tc.get("include_thoughts") is not True:
                f.append("%s: thinking_budget > 0 needs include_thoughts: true" % label)
    return f


def _find_adapter_keys(x, label, out):
    if isinstance(x, dict):
        for k, v in x.items():
            if k == "adapter":
                out.append((label, v))
            _find_adapter_keys(v, label, out)
    elif isinstance(x, list):
        for v in x:
            _find_adapter_keys(v, label, out)


def check_adapters(b, a):
    adir = os.path.join(b.root, "adapters")
    refs = []
    for fr, label, d in b.agents:
        _find_adapter_keys(d, label, refs)
    if not a.allow_adapters:
        f = []
        if os.path.exists(adir):
            f.append("adapters/ present (use --allow-adapters)")
        if refs:
            f.append("adapter: key in " + shown(sorted({l for l, _ in refs})))
        return f
    f = []
    names = sorted(os.listdir(adir)) if os.path.isdir(adir) else []
    if len(names) > 8:
        f.append("%d adapters > 8" % len(names))
    for n in names:
        d = os.path.join(adir, n)
        if not os.path.isdir(d):
            f.append("adapters/%s: not a dir" % n)
            continue
        if not ADAPTER_NAME.match(n):
            f.append("adapters/%s: bad name" % n)
        if not os.path.isfile(os.path.join(d, "adapter_model.safetensors")):
            f.append("adapters/%s: adapter_model.safetensors missing" % n)
        try:
            with open(os.path.join(d, "adapter_config.json"), encoding="utf-8") as fh:
                r = json.load(fh).get("r")
            if not (is_int(r) and 1 <= r <= 128):
                f.append("adapters/%s: r must be int <= 128" % n)
        except (OSError, ValueError, AttributeError):
            f.append("adapters/%s: adapter_config.json missing or invalid" % n)
    for label, v in refs:
        if v not in names:
            f.append("%s: adapter %r not in adapters/" % (label, v))
    return f


def check_eval_config(b, a):
    if "eval_config.yaml" not in b.files:
        return ["eval_config.yaml missing (explicit budgets required)"]
    if "eval_config.yaml" not in b.yamls:
        return []  # parse/include failure already reported
    d = b.yamls["eval_config.yaml"]
    if not isinstance(d, dict) or set(d) != {"evaluation"} or not isinstance(d["evaluation"], dict):
        return ["must be a mapping with only key 'evaluation' (a mapping)"]
    e, f = d["evaluation"], []
    f += ["unknown key %s" % k for k in e if k not in EVAL_KEYS]
    f += ["%s must be a number > 0" % k for k, v in e.items() if k in EVAL_KEYS and not (is_num(v) and v > 0)]
    mt, mc, ts = e.get("max_time_minutes"), e.get("max_tool_calls"), e.get("timeout_seconds")
    for k in ("max_time_minutes", "max_tool_calls"):
        if k not in e:
            f.append("%s missing" % k)
    if mt == 1 and mc == 10:
        f.append("equals official sample values (1 min / 10 calls)")
    if is_num(mt) and mt > 0 and mt != a.max_time_minutes:
        f.append("max_time_minutes %s != fixed %g" % (mt, a.max_time_minutes))
    if is_num(mc) and mc > 0 and mc != a.max_tool_calls:
        f.append("max_tool_calls %s != fixed %g" % (mc, a.max_tool_calls))
    if is_num(ts) and ts > 300:
        f.append("timeout_seconds %s > 300" % ts)
    if is_num(mt) and mt > 0:
        a.hours_note = "projected_worst_case_hours=%.2f" % (120 * (mt + 0.5) / 60)
    return f


def _norm_lines(text):
    lines = [ln.rstrip() for ln in text.splitlines()]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return lines


def read_rules(path):
    """-> (normalised rule lines, error or None)."""
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except (OSError, UnicodeDecodeError):
        return [], "program file unreadable: %s" % path
    bi = next((i for i, ln in enumerate(lines) if RULES_BEGIN in ln), None)
    ei = next((i for i, ln in enumerate(lines) if RULES_END in ln), None)
    if bi is None or ei is None or ei <= bi:
        return [], "FIXED_RULES markers missing or misordered in %s" % path
    rules = _norm_lines("\n".join(lines[bi + 1:ei]))
    if not rules:
        return [], "FIXED_RULES block empty in %s" % path
    return rules, None


def _yaml_strings(x, out):
    if isinstance(x, str):
        out.append(x)
    elif isinstance(x, dict):
        for v in x.values():
            _yaml_strings(v, out)
    elif isinstance(x, list):
        for v in x:
            _yaml_strings(v, out)


def _contains_run(hay, needle):
    n = len(needle)
    return any(hay[i:i + n] == needle for i in range(len(hay) - n + 1))


def check_fixed_rules(b, a):
    rules, err = read_rules(a.program)
    if err:
        return [err]
    texts = []
    for r in b.files:
        ext = os.path.splitext(r)[1].lower()
        if r.startswith("prompts/") and ext in (".md", ".txt"):
            try:
                with open(os.path.join(b.root, r), encoding="utf-8") as fh:
                    texts.append(fh.read())
            except (OSError, UnicodeDecodeError):
                pass
    for d in b.yamls.values():
        _yaml_strings(d, texts)
    if any(_contains_run([ln.rstrip() for ln in t.splitlines()], rules) for t in texts):
        return []
    return ["FIXED RULES block missing or altered in bundle prompts"]


def check_banned_tools(b, a):
    f = []
    for fr, label, d in b.agents:
        tools = d.get("tools")
        for t in tools if isinstance(tools, list) else []:
            if isinstance(t, str) and t in BANNED_TOOLS:
                f.append("%s: banned tool %s" % (label, t))
    rules, _ = read_rules(a.program)
    allowed = set(rules)
    hits = []
    for r in b.files:
        ext = os.path.splitext(r)[1].lower()
        if ext not in PROMPT_EXT:
            continue
        try:
            with open(os.path.join(b.root, r), encoding="utf-8") as fh:
                text = fh.read()
        except (OSError, UnicodeDecodeError):
            continue
        for n, ln in enumerate(text.splitlines(), 1):
            if ln.rstrip() not in allowed:
                names = [t for t in BANNED_TOOLS if t in ln]
                if names:
                    hits.append("%s:%d (%s)" % (r, n, ",".join(names)))
    if hits:
        f.append("banned tool name mentioned outside FIXED RULES at " + shown(hits))
    return f


def load_leak_lines(path, minlen):
    lines = {}
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            if not raw.strip():
                continue
            t = json.loads(raw)
            for key in ("patch", "test_patch"):
                for ln in (t.get(key) or "").splitlines():
                    if ln.startswith(DIFF_HEADERS) or ln.startswith("\\"):
                        continue
                    s = ln[1:].strip() if ln[:1] in "+- " else ln.strip()
                    if len(s) >= minlen:
                        lines.setdefault(s, set()).add(str(t.get("instance_id")))
    return lines


def check_leak(b, a):
    try:
        lines = load_leak_lines(a.tasks, a.leak_min)
    except (OSError, ValueError, AttributeError) as e:
        return ["cannot read tasks file: %s" % type(e).__name__]
    hits = []
    for r in b.files:
        if os.path.splitext(r)[1].lower() not in TEXT_EXT:
            continue
        with open(os.path.join(b.root, r), "rb") as fh:
            text = fh.read().decode("utf-8", "replace")
        for n, ln in enumerate(text.splitlines(), 1):
            ids = lines.get(ln.strip())
            if ids:
                hits.append("%s:%d (task %s)" % (r, n, ",".join(sorted(ids))))
    return ["gold-patch line match at " + shown(hits)] if hits else []


CHECKS = [("root_config", check_root_config), ("files", check_files), ("yaml_parse", check_yaml_parse),
          ("includes", check_includes), ("model", check_model), ("agents", check_agents),
          ("skills", check_skills), ("gen_config", check_gen_config), ("adapters", check_adapters),
          ("eval_config", check_eval_config), ("fixed_rules", check_fixed_rules),
          ("banned_tools", check_banned_tools), ("leak", check_leak)]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="check_bundle.py", description=__doc__.splitlines()[0])
    ap.add_argument("bundle_dir")
    ap.add_argument("--model", default="gemma-4-31b-it-qat-w4a16-ct")
    ap.add_argument("--allow-adapters", action="store_true")
    ap.add_argument("--max-tool-calls", type=float, default=28)
    ap.add_argument("--max-time-minutes", type=float, default=8)
    ap.add_argument("--program", default=os.path.join(REPO, "automl", "program.md"))
    ap.add_argument("--tasks", default=os.path.join(REPO, "data", "tasks.jsonl"))
    ap.add_argument("--leak-min", type=int, default=30)
    a = ap.parse_args(argv)
    if not os.path.isdir(a.bundle_dir):
        print("usage error: not a directory: %s" % a.bundle_dir, file=sys.stderr)
        return 2
    a.hours_note = ""
    b = Bundle(a.bundle_dir)
    fails = 0
    for name, fn in CHECKS:
        if name == "leak" and not os.path.isfile(a.tasks):
            print("WARN leak: tasks file not found (%s), skipped" % a.tasks)
            continue
        problems = fn(b, a)
        if problems:
            fails += 1
            detail = "; ".join(problems)
            print("FAIL %s: %s" % (name, detail if len(detail) <= 400 else detail[:400] + "..."))
        else:
            print(("ok   %s  %s" % (name, a.hours_note) if name == "eval_config" and a.hours_note
                   else "ok   %s" % name).rstrip())
    print("RESULT: OK" if not fails else "RESULT: FAIL (%d failures)" % fails)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
