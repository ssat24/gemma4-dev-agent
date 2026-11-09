"""Tests for check_bundle.py. Fixtures are built in tempdirs; repo data/ is only read."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(os.path.dirname(TOOLS))
SCRIPT = os.path.join(TOOLS, "check_bundle.py")
BASE = os.path.join(REPO, "automl", "base")
SAMPLE = os.path.join(REPO, "data", "sample_submission")
LEAK_LINE = "result = compute_unique_marker_value(alpha, beta)"


def run(bundle, *args):
    p = subprocess.run([sys.executable, "-I", SCRIPT, bundle, *args], capture_output=True, text=True,
                       cwd=tempfile.gettempdir())
    status = {}
    for line in p.stdout.splitlines():
        m = re.match(r"(ok  |FAIL) (\w+)", line)
        if m:
            status[m.group(2)] = m.group(1).strip()
    return p.returncode, p.stdout, status


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cb_test_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.b = os.path.join(self.tmp, "bundle")
        shutil.copytree(BASE, self.b, symlinks=True)

    def p(self, *parts):
        return os.path.join(self.b, *parts)

    def write(self, rel, text):
        path = self.p(rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def read(self, rel):
        with open(self.p(rel), encoding="utf-8") as f:
            return f.read()

    def sub(self, rel, old, new):
        text = self.read(rel)
        self.assertIn(old, text)
        self.write(rel, text.replace(old, new))

    def add_sub_agent(self):
        """Give the (sub-agent-free) base copy one agent_tool sub-agent with its own prompt."""
        self.write("prompts/analyzer.md", "You analyse code.\n")
        self.write("sub_agents/code_analyzer.yaml",
                   "name: code_analyzer\nmodel: gemma-4-31b-it-qat-w4a16-ct\n"
                   "instruction: !include ../prompts/analyzer.md\ntools:\n  - read_file\n")
        self.sub("agent.yaml", "  - submit_patch\n",
                 "  - submit_patch\n  - agent_tool:\n      config_path: sub_agents/code_analyzer.yaml\n")

    def assert_fails_only(self, check, *args):
        code, out, st = run(self.b, *args)
        self.assertEqual(code, 1, out)
        self.assertEqual(st.get(check), "FAIL", out)
        self.assertEqual({k for k, v in st.items() if v == "FAIL"}, {check}, out)
        return out

    def assert_ok(self, *args):
        code, out, st = run(self.b, *args)
        self.assertEqual(code, 0, out)
        self.assertTrue(out.rstrip().endswith("RESULT: OK"), out)
        return out


class RealBundles(unittest.TestCase):
    def test_base_passes(self):
        code, out, _ = run(BASE)
        self.assertEqual(code, 0, out)
        self.assertIn("RESULT: OK", out)

    def test_sample_fails(self):
        code, out, st = run(SAMPLE)
        self.assertEqual(code, 1, out)
        self.assertEqual(st["adapters"], "FAIL")
        self.assertEqual(st["eval_config"], "FAIL")
        self.assertEqual(st["banned_tools"], "FAIL")
        self.assertEqual(st["fixed_rules"], "FAIL")
        # the sample's own `!include ../prompts/...` must be accepted
        self.assertEqual(st["includes"], "ok")

    def test_usage_error(self):
        code, _, _ = run(os.path.join(self.id(), "does-not-exist"))
        self.assertEqual(code, 2)


class Mutations(Fixture):
    def test_symlink(self):
        os.symlink(self.p("prompts", "system.md"), self.p("prompts", "link.md"))
        self.assert_fails_only("files")

    def test_ds_store(self):
        self.write(".DS_Store", "x")
        out = self.assert_fails_only("files")
        self.assertIn(".DS_Store", out)

    def test_gitkeep_and_bin(self):
        self.write("prompts/.gitkeep", "")
        self.write("w.bin", "x")
        self.assert_fails_only("files")

    def test_py_outside_skills(self):
        self.write("tools/x.py", "print(1)\n")
        self.assert_fails_only("files")

    def test_py_in_skill_scripts_ok(self):
        self.write("skills/demo/SKILL.md", "---\nname: demo\ndescription: d\n---\nbody\n")
        self.write("skills/demo/scripts/run.py", "print(1)\n")
        self.assert_ok()

    def test_sub_agent_model_differs(self):
        self.add_sub_agent()
        self.assert_ok()
        self.sub("sub_agents/code_analyzer.yaml", "gemma-4-31b-it-qat-w4a16-ct", "gemma-4-e4b-it-qat-w4a16-ct")
        self.assert_fails_only("model")

    def test_model_prefix_stripped(self):
        self.sub("agent.yaml", "model: gemma", "model: openai/gemma")
        self.assert_ok()

    def test_model_flag(self):
        self.assert_fails_only("model", "--model", "gemma-4-e4b-it-qat-w4a16-ct")

    def test_thinking_level(self):
        self.sub("configs/sampling.yaml", "thinking_config:\n", "thinking_config:\n  thinking_level: high\n")
        self.assert_fails_only("gen_config")

    def test_tools_in_gen_config(self):
        with open(self.p("configs", "sampling.yaml"), "a") as f:
            f.write("tools: []\n")
        self.assert_fails_only("gen_config")

    def test_thinking_budget_too_big(self):
        self.sub("configs/sampling.yaml", "thinking_budget: 4096", "thinking_budget: 40000")
        self.assert_fails_only("gen_config")

    def test_thinking_without_include_thoughts(self):
        self.sub("configs/sampling.yaml", "include_thoughts: true", "include_thoughts: false")
        self.assert_fails_only("gen_config")

    def test_include_escapes_root(self):
        self.add_sub_agent()
        with open(os.path.join(self.tmp, "x.md"), "w") as f:
            f.write("outside\n")
        self.sub("sub_agents/code_analyzer.yaml", "!include ../prompts/analyzer.md", "!include ../../x.md")
        code, out, st = run(self.b)
        self.assertEqual(code, 1, out)
        self.assertEqual(st["includes"], "FAIL", out)

    def test_include_missing_and_absolute(self):
        self.sub("agent.yaml", "!include prompts/system.md", "!include prompts/nope.md")
        self.assertEqual(run(self.b)[2]["includes"], "FAIL")
        self.sub("agent.yaml", "!include prompts/nope.md", "!include /etc/hosts")
        self.assertEqual(run(self.b)[2]["includes"], "FAIL")

    def test_include_cycle(self):
        self.write("configs/a.yaml", "x: !include b.yaml\n")
        self.write("configs/b.yaml", "y: !include a.yaml\n")
        self.assertEqual(run(self.b)[2]["includes"], "FAIL")

    def test_yaml_syntax_error(self):
        self.write("configs/bad.yaml", "a: [1, 2\n")
        self.assertEqual(run(self.b)[2]["yaml_parse"], "FAIL")

    def test_two_root_configs(self):
        shutil.copy(self.p("agent.yaml"), self.p("root_agent.yaml"))
        code, out, st = run(self.b)
        self.assertEqual(code, 1, out)
        self.assertEqual(st["root_config"], "FAIL")

    def test_no_root_config(self):
        os.remove(self.p("agent.yaml"))
        self.assertEqual(run(self.b)[2]["root_config"], "FAIL")

    def test_max_time_minutes(self):
        for bad in (7, 9):
            self.sub("eval_config.yaml", "max_time_minutes: 8", "max_time_minutes: %d" % bad)
            out = self.assert_fails_only("eval_config")
            self.assertIn("max_time_minutes %d != fixed 8" % bad, out)
            self.sub("eval_config.yaml", "max_time_minutes: %d" % bad, "max_time_minutes: 8")
        self.assert_ok()

    def test_max_tool_calls(self):
        for bad in (27, 29):
            self.sub("eval_config.yaml", "max_tool_calls: 28", "max_tool_calls: %d" % bad)
            out = self.assert_fails_only("eval_config")
            self.assertIn("max_tool_calls %d != fixed 28" % bad, out)
            self.sub("eval_config.yaml", "max_tool_calls: %d" % bad, "max_tool_calls: 28")
        self.assert_ok()

    def test_fixed_values_flags(self):
        self.sub("eval_config.yaml", "max_time_minutes: 8", "max_time_minutes: 9")
        self.sub("eval_config.yaml", "max_tool_calls: 28", "max_tool_calls: 29")
        self.assert_ok("--max-time-minutes", "9", "--max-tool-calls", "29")

    def test_worst_case_hours_is_info_only(self):
        out = self.assert_ok()
        self.assertIn("projected_worst_case_hours=17.00", out)

    def test_eval_config_sample_values(self):
        self.sub("eval_config.yaml", "max_time_minutes: 8", "max_time_minutes: 1")
        self.sub("eval_config.yaml", "max_tool_calls: 28", "max_tool_calls: 10")
        out = self.assert_fails_only("eval_config", "--max-time-minutes", "1", "--max-tool-calls", "10")
        self.assertIn("official sample", out)

    def test_timeout_seconds_cap(self):
        self.sub("eval_config.yaml", "timeout_seconds: 120", "timeout_seconds: 301")
        self.assert_fails_only("eval_config")

    def test_eval_config_deleted(self):
        os.remove(self.p("eval_config.yaml"))
        self.assert_fails_only("eval_config")

    def test_unknown_tool(self):
        self.sub("agent.yaml", "  - run_command\n", "  - run_command\n  - rm_rf\n")
        self.assert_fails_only("agents")

    def test_agent_tool_missing_config(self):
        self.add_sub_agent()
        self.sub("agent.yaml", "sub_agents/code_analyzer.yaml", "sub_agents/missing.yaml")
        code, out, st = run(self.b)
        self.assertEqual(st["agents"], "FAIL", out)

    def test_bad_agent_class_and_loop(self):
        self.sub("agent.yaml", "name: swe_baseline_agent", "name: swe_baseline_agent\nagent_class: LoopAgent")
        self.assert_fails_only("agents")
        self.sub("agent.yaml", "agent_class: LoopAgent", "agent_class: LoopAgent\nmax_iterations: 3")
        self.assert_ok()

    def test_skill_wrong_name(self):
        self.write("skills/demo/SKILL.md", "---\nname: other\ndescription: d\n---\nbody\n")
        self.assert_fails_only("skills")
        self.write("skills/demo/SKILL.md", "no frontmatter\n")
        self.assert_fails_only("skills")
        self.write("skills/demo/SKILL.md", "---\nname: demo\ndescription: d\n---\nbody\n")
        self.assert_ok()

    def test_adapters(self):
        self.write("adapters/main_lora/adapter_config.json", json.dumps({"r": 16}))
        self.write("adapters/main_lora/adapter_model.safetensors", "stub")
        self.assert_fails_only("adapters")
        self.assert_ok("--allow-adapters")
        self.write("adapters/main_lora/adapter_config.json", json.dumps({"r": 256}))
        self.assertEqual(run(self.b, "--allow-adapters")[2]["adapters"], "FAIL")

    def test_adapter_key_without_dir(self):
        self.sub("agent.yaml", "model: gemma", "adapter: main_lora\nmodel: gemma")
        self.assert_fails_only("adapters")


def rules_block():
    """Normalised FIXED RULES lines from the real program.md (read only)."""
    with open(os.path.join(REPO, "automl", "program.md"), encoding="utf-8") as f:
        lines = f.read().splitlines()
    b = next(i for i, ln in enumerate(lines) if "<!-- FIXED_RULES:BEGIN" in ln)
    e = next(i for i, ln in enumerate(lines) if "<!-- FIXED_RULES:END -->" in ln)
    return [ln.rstrip() for ln in lines[b + 1:e]]


class FixedRules(Fixture):
    def edit_rules_line(self, idx, fn):
        rules = rules_block()
        text = self.read("prompts/system.md")
        old = rules[idx]
        self.assertIn(old, text)
        self.write("prompts/system.md", text.replace(old, fn(old)))

    def test_rules_present_in_base_copy(self):
        self.assertIn("\n".join(rules_block()), self.read("prompts/system.md"))
        self.assert_ok()

    def test_delete_rules_line(self):
        self.edit_rules_line(2, lambda old: "")
        out = self.assert_fails_only("fixed_rules")
        self.assertIn("FIXED RULES block missing or altered in bundle prompts", out)

    def test_alter_rules_word(self):
        self.edit_rules_line(3, lambda old: old.replace("Never", "Always", 1))
        self.assert_fails_only("fixed_rules")

    def test_trailing_space_tolerated(self):
        self.edit_rules_line(1, lambda old: old + "   ")
        self.assert_ok()

    def test_rules_interrupted_by_extra_line(self):
        self.edit_rules_line(2, lambda old: old + "\nextra line")
        self.assert_fails_only("fixed_rules")

    def test_program_without_markers(self):
        prog = os.path.join(self.tmp, "program.md")
        with open(prog, "w") as f:
            f.write("# no markers here\n")
        code, out, st = run(self.b, "--program", prog)
        self.assertEqual(code, 1, out)
        self.assertEqual(st["fixed_rules"], "FAIL", out)
        self.assertIn("markers missing", out)

    def test_program_missing(self):
        code, out, st = run(self.b, "--program", os.path.join(self.tmp, "nope.md"))
        self.assertEqual(code, 1, out)
        self.assertEqual(st["fixed_rules"], "FAIL", out)

    def test_rules_via_alt_program(self):
        prog = os.path.join(self.tmp, "program.md")
        with open(prog, "w") as f:
            f.write("x\n<!-- FIXED_RULES:BEGIN -->\n\nOnly line\n\n<!-- FIXED_RULES:END -->\n")
        # banned_tools may also fail here: the real rules lines are not in this alt program
        self.assertEqual(run(self.b, "--program", prog)[2]["fixed_rules"], "FAIL")
        self.write("prompts/extra.md", "pre\nOnly line  \npost\n")
        self.assertEqual(run(self.b, "--program", prog)[2]["fixed_rules"], "ok")


class BannedTools(Fixture):
    def test_banned_tool_in_agent_yaml(self):
        self.sub("agent.yaml", "  - run_command\n", "  - run_command\n  - search_similar_code\n")
        code, out, st = run(self.b)
        self.assertEqual(code, 1, out)
        self.assertEqual({k for k, v in st.items() if v == "FAIL"}, {"agents", "banned_tools"}, out)

    def test_banned_tool_in_sub_agent(self):
        self.write("sub_agents/s.yaml", "name: s\nmodel: gemma-4-31b-it-qat-w4a16-ct\ntools:\n  - get_code_subgraph\n")
        self.sub("agent.yaml", "  - get_status\n", "  - get_status\n  - agent_tool:\n      config_path: sub_agents/s.yaml\n")
        code, out, st = run(self.b)
        self.assertEqual(code, 1, out)
        self.assertEqual(st["banned_tools"], "FAIL", out)
        self.assertEqual(st["agents"], "FAIL", out)

    def test_mention_outside_rules(self):
        self.write("prompts/extra.md", "Try `get_code_neighbors` first.\n")
        out = self.assert_fails_only("banned_tools")
        self.assertIn("prompts/extra.md:1", out)

    def test_mention_in_system_prompt_non_rules_line(self):
        with open(self.p("prompts", "system.md"), "a") as f:
            f.write("\nUse get_code_neighbors to explore.\n")
        self.assert_fails_only("banned_tools")

    def test_mention_in_yaml_comment(self):
        with open(self.p("agent.yaml"), "a") as f:
            f.write("# search_similar_code is useful\n")
        self.assert_fails_only("banned_tools")

    def test_mention_in_skill(self):
        self.write("skills/demo/SKILL.md", "---\nname: demo\ndescription: d\n---\nuse get_code_subgraph\n")
        self.assert_fails_only("banned_tools")


class Leak(Fixture):
    def make_tasks(self):
        tasks = os.path.join(self.tmp, "tasks.jsonl")
        patch = "diff --git a/f.py b/f.py\n--- a/f.py\n+++ b/f.py\n@@ -1,2 +1,2 @@\n-old = 1\n+    %s\n" % LEAK_LINE
        with open(tasks, "w") as f:
            f.write(json.dumps({"instance_id": "demo__repo-1", "patch": patch, "test_patch": ""}) + "\n")
        return tasks

    def test_leak_detected_without_echo(self):
        tasks = self.make_tasks()
        self.assert_ok("--tasks", tasks)
        with open(self.p("prompts", "system.md"), "a") as f:
            f.write("\n" + LEAK_LINE + "\n")
        code, out, st = run(self.b, "--tasks", tasks)
        self.assertEqual(code, 1, out)
        self.assertEqual(st["leak"], "FAIL", out)
        self.assertIn("demo__repo-1", out)
        self.assertIn("prompts/system.md", out)
        self.assertNotIn(LEAK_LINE, out)
        self.assertNotIn("compute_unique_marker_value", out)

    def test_short_lines_ignored(self):
        tasks = self.make_tasks()
        with open(self.p("prompts", "system.md"), "a") as f:
            f.write("\nold = 1\n")
        self.assert_ok("--tasks", tasks)

    def test_missing_tasks_warns(self):
        code, out, st = run(self.b, "--tasks", os.path.join(self.tmp, "none.jsonl"))
        self.assertEqual(code, 0, out)
        self.assertIn("WARN leak", out)


if __name__ == "__main__":
    unittest.main()
