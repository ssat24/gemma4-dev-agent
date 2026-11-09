import contextlib
import csv
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1]
REAL_ROOT = TOOLS.parents[1]
sys.path.insert(0, str(TOOLS))
import score  # noqa: E402

GOLD_MARK = "GOLD_SECRET_BODY_LINE"
GOLD = f"--- a/src/lib/core.py\n+++ b/src/lib/core.py\n@@ -1 +1 @@\n-x\n+{GOLD_MARK}\n"
OK_PATCH = "diff --git a/src/lib/core.py b/src/lib/core.py\n--- a/src/lib/core.py\n+++ b/src/lib/core.py\n@@ -1 +1 @@\n-a\n+b\n"
OTHER_PATCH = OK_PATCH.replace("core.py", "other.py")
EDIT_OK = '{"status": "ok", "filepath": "x"}'
EDIT_ERR = '{"status": "error", "error_message": "nope"}'


def cmd(c):
    return ("run_command", {"command": c}, None)


def edit(path="src/lib/core.py", obs=EDIT_OK):
    return ("edit_file", {"filepath": path, "old_string": "a", "new_string": "b"}, obs)


def make_run(rdir, tasks, command="--max-tool-calls 28 --max-time-minutes 8"):
    """tasks: list of dicts (id, resolved, size, dur, tool_calls, calls, log, patch, error, tokens)."""
    rdir = Path(rdir)
    for sub in ("patches", "test_outputs", "traces"):
        (rdir / sub).mkdir(parents=True, exist_ok=True)
    (rdir / "command.txt").write_text("swegemma eval " + command + " --task-ids x\n")
    rows = []
    for t in tasks:
        tid = t["id"]
        calls = t.get("calls", [])
        rows.append({"instance_id": tid, "repo": "r/r", "resolved": t.get("resolved", False),
                     "agent_patch_size": t.get("size", len(t.get("patch", ""))), "test_exit_code": 1,
                     "duration_seconds": t.get("dur", 60.0), "error": t.get("error"),
                     "tool_calls": t.get("tool_calls", len(calls))})
        if t.get("patch") is not None:
            (rdir / "patches" / f"{tid}.patch").write_text(t["patch"])
        if "log" in t:
            (rdir / "test_outputs" / f"{tid}.log").write_text(t["log"])
        if "runlog" in t:
            (rdir / "logs").mkdir(exist_ok=True)
            (rdir / "logs" / f"{tid}.log").write_text(t["runlog"])
        steps = [{"step_id": 1, "source": "user", "message": "hi"}]
        if "agent_text" in t:
            steps.append({"step_id": 99, "source": "agent", "message": t["agent_text"]})
        for i, (name, args, obs) in enumerate(calls):
            step = {"step_id": i + 2, "source": "agent",
                    "tool_calls": [{"tool_call_id": f"c{i}", "function_name": name, "arguments": args}]}
            if obs is not None:
                step["observation"] = {"content": obs} if i % 2 == 0 else obs  # dict and str forms
            steps.append(step)
        trace = {"schema_version": "1", "agent": {}, "steps": steps,
                 "final_metrics": {"total_tokens": t.get("tokens", 1000)}}
        (rdir / "traces" / f"trace_{tid}.json").write_text(json.dumps(trace))
    (rdir / "task_results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return rdir


def run_main(*args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = score.main([str(a) for a in args])
    assert rc == 0
    return buf.getvalue()


def parse_block(out):
    d = {}
    for line in out.splitlines()[1:]:
        if not line.strip():
            break
        d[line[:19].strip().rstrip(":")] = line[19:]
    return d


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.root = self.tmp / "repo"
        (self.root / "data").mkdir(parents=True)
        (self.root / "data" / "tasks.jsonl").write_text("".join(
            json.dumps({"instance_id": i, "patch": GOLD}) + "\n" for i in ("t1", "t2", "t3", "t4", "t5")))
        (self.root / "automl").mkdir()
        self.runs = self.tmp / "runs"
        self.runs.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def tag(self, **spec):
        """Tag a single unresolved task with the default caps; return its tag list."""
        spec.setdefault("id", "t1")
        run = make_run(self.runs / "one", [spec])
        res = score.score_run(run, self.root)
        return res["tasks"][0]["tags"]


class ShowMetrics(Base):
    def test_metrics(self):
        run = make_run(self.runs / "m", [
            {"id": "t1", "resolved": True, "dur": 60, "tool_calls": 5, "patch": OK_PATCH, "tokens": 1500,
             "calls": [cmd("ls"), cmd("cat a"), edit(), cmd("x1")]},
            {"id": "t2", "dur": 480, "tool_calls": 28, "size": 0, "calls": [cmd("ls")], "tokens": 2500, "log": ""},
            {"id": "t3", "dur": 120, "tool_calls": 10, "patch": OTHER_PATCH, "tokens": 1000, "log": "",
             "calls": [cmd("a"), cmd("b"), cmd("c"), cmd("d"), edit("lib/y.py")]},
            {"id": "t4", "dur": 300, "tool_calls": 3, "patch": OK_PATCH, "tokens": 0, "log": ""},
        ])
        out = run_main("show", run, "--version", "v009", "--tier", "dev", "--no-meta", "--root", self.root)
        self.assertTrue(out.startswith("---\nversion:           v009\ntier:              dev\n"))
        b = parse_block(out)
        self.assertEqual(b["passed"], "1")
        self.assertEqual(b["n"], "4")
        self.assertEqual(b["pass_ids"], "t1")
        self.assertEqual(b["mean_min"], "4.0")  # (60+480+120+300)/4/60
        self.assertEqual(b["p90_min"], "8.0")  # nearest rank: ceil(3.6)=4th of 4
        self.assertEqual(b["max_time_stops"], "1")
        self.assertEqual(b["call_cap_stops"], "1")
        self.assertEqual(b["empty_patches"], "1")
        self.assertEqual(b["calls_before_edit"], "3.0")  # (2 + 4) / 2
        self.assertEqual(b["tokens_k"], "5.0")
        self.assertIn("understanding_failure=", b["fail_tags"])

    def test_no_edit_is_na_and_no_fail_is_dash(self):
        run = make_run(self.runs / "n", [{"id": "t1", "resolved": True, "patch": OK_PATCH, "calls": [cmd("ls")]}])
        b = parse_block(run_main("show", run, "--no-meta", "--root", self.root))
        self.assertEqual(b["calls_before_edit"], "n/a")
        self.assertEqual(b["fail_tags"], "-")
        self.assertEqual((b["version"], b["tier"]), ("-", "-"))

    def test_mean_rounding_value(self):
        run = make_run(self.runs / "r", [{"id": "t1", "dur": 90, "patch": OK_PATCH, "resolved": True}])
        self.assertEqual(parse_block(run_main("show", run, "--no-meta", "--root", self.root))["mean_min"], "1.5")

    def test_caps_from_command_and_defaults(self):
        t = {"id": "t1", "dur": 100, "tool_calls": 50, "patch": OK_PATCH}
        run = make_run(self.runs / "c", [t], command="--max-tool-calls 50 --max-time-minutes 2")
        b = parse_block(run_main("show", run, "--no-meta", "--root", self.root))
        self.assertEqual((b["call_cap_stops"], b["max_time_stops"]), ("1", "0"))  # 100s < 0.95*120
        self.assertEqual(score.read_caps(self.runs / "nonexistent"), (28, 8.0))

    def test_version_tier_from_path(self):
        d = self.tmp / "results" / "automl" / "v012" / "dev_1109_0800"
        make_run(d, [{"id": "t1", "resolved": True, "patch": OK_PATCH}])
        b = parse_block(run_main("show", d, "--no-meta", "--root", self.root))
        self.assertEqual((b["version"], b["tier"]), ("v012", "dev"))

    def test_tasks_table(self):
        run = make_run(self.runs / "tt", [{"id": "t1", "size": 0, "log": "", "calls": [cmd("ls")]}])
        out = run_main("show", run, "--tasks", "--no-meta", "--root", self.root)
        self.assertIn("t1", out.split("\n\n", 1)[1])
        self.assertIn("understanding_failure", out.split("\n\n", 1)[1])

    def test_missing_files_do_not_crash(self):
        run = self.runs / "bare"
        run.mkdir()
        (run / "task_results.jsonl").write_text(json.dumps({"instance_id": "t1", "resolved": False}) + "\n")
        out = run_main("show", run, "--no-meta", "--root", self.root)
        self.assertIn("understanding_failure=1", out)


class Tags(Base):
    def test_env_blocked(self):
        log = ("/usr/local/lib/python3.13/site-packages/pydantic/errors.py:9: in <module>\n"
               "E   ModuleNotFoundError: No module named 'typing_inspection'\n")
        self.assertEqual(self.tag(log=log, patch=OK_PATCH)[0], "env_blocked")

    # The two tests below used 'mylib' (a foreign module) to show "no site-packages frame -> not env_blocked".
    # That encoded the old rule; a foreign missing module is now env_blocked, so they use an own-root module.
    def test_env_not_blocked_without_site_packages(self):
        log = "E   ModuleNotFoundError: No module named 'fastapi.mylib'\n"
        self.assertNotIn("env_blocked", self.tag(log=log, patch=OK_PATCH))

    def test_env_not_blocked_by_pytest_frames_only(self):
        log = ("/usr/lib/python3/site-packages/_pytest/python.py:500: in importtestmodule\n"
               "E   ModuleNotFoundError: No module named 'fastapi.mylib'\n")
        self.assertNotIn("env_blocked", self.tag(log=log, patch=OK_PATCH))

    def test_env_blocked_foreign_module_from_test_file_only(self):
        log = ("tests/test_x.py:3: in <module>\n    from inline_snapshot import snapshot\n"
               "/usr/lib/python3/site-packages/_pytest/python.py:500: in importtestmodule\n"
               "E   ModuleNotFoundError: No module named 'inline_snapshot'\n")
        tags = self.tag(log=log, patch=OK_PATCH)
        self.assertEqual(tags[0], "env_blocked")
        self.assertEqual(self.tag(log=log, patch=OK_PATCH + OK_PATCH.replace("core.py", "other.py"))[0], "env_blocked")
        dotted = "E   ModuleNotFoundError: No module named 'inline_snapshot.extra'\n"
        self.assertEqual(self.tag(log=dotted, patch=OK_PATCH)[0], "env_blocked")
        imp = "E   ImportError: cannot import; No module named \"yaml\"\n"
        self.assertEqual(self.tag(log=imp, patch=OK_PATCH)[0], "env_blocked")

    def test_env_not_blocked_for_own_import_roots(self):
        for mod in ["fastapi.newmod", "fastapi", "rich.newmod", "requests.x", "httpx.y", "tests.helpers",
                    "docs_src.a.b", "scripts.gen", "conftest", "utils.z"]:
            log = f"E   ModuleNotFoundError: No module named '{mod}'\n"
            self.assertNotIn("env_blocked", self.tag(log=log, patch=OK_PATCH), mod)
        self.assertEqual(self.tag(log="E   ModuleNotFoundError: No module named 'fastapi.newmod'\n",
                                  patch=OK_PATCH), ["wrong_fix"])
        self.assertIn("fastapi", score.OWN_IMPORT_ROOTS)
        self.assertNotIn("starlette", score.OWN_IMPORT_ROOTS)
        starlette = "E   ModuleNotFoundError: No module named 'starlette.x'\n"
        self.assertEqual(self.tag(log=starlette, patch=OK_PATCH)[0], "env_blocked")

    def test_env_blocked_starlette_on_startup(self):
        log = ("______ ERROR collecting tests/test_x.py ______\n"
               "fastapi/routing.py:921: in __init__\n"
               "E   TypeError: Router.__init__() got an unexpected keyword argument 'on_startup'\n")
        self.assertEqual(self.tag(log=log, patch=OK_PATCH)[0], "env_blocked")
        self.assertEqual(self.tag(log=log, patch=OK_PATCH + OK_PATCH.replace("core.py", "o.py"))[0], "env_blocked")
        shut = log.replace("on_startup", "on_shutdown")
        self.assertEqual(self.tag(log=shut, patch=OK_PATCH)[0], "env_blocked")
        star = log.replace("fastapi/routing.py", "starlette/applications.py")
        self.assertEqual(self.tag(log=star, patch=OK_PATCH)[0], "env_blocked")

    def test_on_startup_not_env_blocked_without_context(self):
        err = "E   TypeError: Router.__init__() got an unexpected keyword argument 'on_startup'\n"
        # no collection context
        self.assertNotIn("env_blocked", self.tag(log="fastapi/routing.py:9: in x\n" + err, patch=OK_PATCH))
        # collection, but no fastapi/starlette frame (e.g. the agent's own code)
        own = "ERROR collecting tests/test_x.py\napp/mine.py:3: in f\n" + err
        self.assertNotIn("env_blocked", self.tag(log=own, patch=OK_PATCH))
        # other kwarg
        other = "ERROR collecting tests/t.py\nfastapi/routing.py:9\nE   TypeError: f() got an unexpected keyword argument 'x'\n"
        self.assertNotIn("env_blocked", self.tag(log=other, patch=OK_PATCH))

    def test_env_blocked_httpbin_fixture(self):
        log = ("file /workspace/tests/conftest.py, line 25\n  def httpbin(httpbin):\n"
               "E       recursive dependency involving fixture 'httpbin' detected\n")
        self.assertEqual(self.tag(log=log, patch=OK_PATCH)[0], "env_blocked")
        self.assertEqual(self.tag(log=log, patch=OK_PATCH + OK_PATCH.replace("core.py", "o.py"))[0], "env_blocked")
        self.assertNotIn("env_blocked", self.tag(log="E   recursive dependency involving fixture 'other' detected\n",
                                                 patch=OK_PATCH))

    def test_bad_edit_variants(self):
        self.assertEqual(self.tag(log="SyntaxError: bad", patch=OK_PATCH), ["bad_edit"])
        self.assertEqual(self.tag(log="IndentationError: x", patch=OK_PATCH), ["bad_edit"])
        self.assertEqual(self.tag(error="Failed to apply agent patch: x", patch=OK_PATCH, log=""), ["bad_edit"])
        calls = [edit(obs=EDIT_ERR)] * 3
        self.assertEqual(self.tag(calls=calls, patch=OK_PATCH, log=""), ["bad_edit"])
        self.assertEqual(self.tag(calls=calls[:2], patch=OK_PATCH, log=""), ["wrong_fix"])

    def test_too_much_iteration_variants(self):
        base = dict(patch=OK_PATCH, log="")
        self.assertIn("too_much_iteration", self.tag(tool_calls=28, **base))
        self.assertIn("too_much_iteration", self.tag(dur=8 * 60 * 0.95, **base))
        late = [cmd(f"ls d{chr(97 + i)}") for i in range(15)] + [edit()]
        self.assertIn("too_much_iteration", self.tag(calls=late, **base))
        ok = [cmd(f"ls d{chr(97 + i)}") for i in range(14)] + [edit()]
        self.assertEqual(self.tag(calls=ok, **base), ["wrong_fix"])
        rep = [cmd("python3 -c 'print(1)'"), cmd("python3  -c 'print(2)'"), cmd("PYTHON3 -c 'print(3)'")]
        self.assertIn("too_much_iteration", self.tag(calls=rep, **base))
        self.assertNotIn("too_much_iteration", self.tag(calls=rep[:2], **base))

    def test_wrong_tool_selection_variants(self):
        base = dict(patch=OK_PATCH, log="")
        bad = [("search_similar_code", {"q": "x"}, None), ("get_code_neighbors", {}, None),
               ("get_code_subgraph", {}, None)]
        for c in bad:
            self.assertIn("wrong_tool_selection", self.tag(calls=[c], **base), c[0])
        for c in ["pytest", "pytest -x -q", "pytest .", "python -m pytest tests/", "pytest tests", "cd /workspace && pytest",
                  "python -m unittest discover", "pytest -k foo", "cat /etc/passwd", "ls /usr/lib", "pip install foo",
                  "uv pip install foo", "curl http://x", "wget http://x"]:
            self.assertIn("wrong_tool_selection", self.tag(calls=[cmd(c)], **base), c)
        for c in ["pytest tests/test_a.py", "pytest tests/test_a.py -k test_foo -x", "pytest tests/test_a.py::T::t",
                  "cat /tmp/x", "ls /workspace/src", "grep -r foo src"]:
            self.assertNotIn("wrong_tool_selection", self.tag(calls=[cmd(c)], **base), c)
        for path in ["tests/test_x.py", "test/foo.py", "pkg/test_foo.py", "pkg/foo_test.py", "conftest.py"]:
            call = ("write_file", {"filepath": path, "content": "x"}, None)
            self.assertIn("wrong_tool_selection", self.tag(calls=[call], **base), path)
        self.assertNotIn("wrong_tool_selection", self.tag(calls=[edit("src/lib/core.py")], **base))

    def test_understanding_failure(self):
        self.assertEqual(self.tag(size=0, log=""), ["understanding_failure"])
        self.assertEqual(self.tag(patch=OTHER_PATCH, log=""), ["understanding_failure"])
        test_only = OK_PATCH.replace("src/lib/core.py", "tests/test_core.py")
        self.assertEqual(self.tag(patch=test_only, log=""), ["understanding_failure"])

    def test_empty_patch_with_budget_gone_is_iteration_only(self):
        self.assertEqual(self.tag(size=0, tool_calls=30, log=""), ["too_much_iteration"])

    def test_patch_hygiene_is_secondary(self):
        # old rule: hygiene alone was the primary tag; now wrong_fix is primary and hygiene stays in tags
        new = ("diff --git a/repro_issue.py b/repro_issue.py\nnew file mode 100644\n--- /dev/null\n"
               "+++ b/repro_issue.py\n@@ -0,0 +1 @@\n+print(1)\n")
        self.assertEqual(self.tag(patch=OK_PATCH + new, log=""), ["wrong_fix", "patch_hygiene"])
        cfg = OK_PATCH + OK_PATCH.replace("src/lib/core.py", "pytest.ini")
        self.assertEqual(self.tag(patch=cfg, log=""), ["wrong_fix", "patch_hygiene"])
        run = make_run(self.runs / "ph", [{"id": "t1", "patch": OK_PATCH + new, "log": ""}])
        res = score.score_run(run, self.root)
        self.assertEqual(res["tasks"][0]["primary"], "wrong_fix")
        self.assertEqual(res["fail_tags"], {"wrong_fix": 1})
        # hygiene with a higher-precedence tag keeps that tag primary
        self.assertEqual(self.tag(patch=OK_PATCH + new, log="", tool_calls=40)[0], "too_much_iteration")
        self.assertIn("patch_hygiene", self.tag(patch=OK_PATCH + new, log="", tool_calls=40))
        # no failed task can have primary patch_hygiene
        for kw in [dict(size=0, log=""), dict(patch=OTHER_PATCH + new, log=""), dict(patch=new, log="")]:
            self.assertNotEqual(self.tag(**kw)[0], "patch_hygiene", kw)
        self.assertEqual(self.tag(patch=new, log="")[0], "understanding_failure")  # no gold overlap
        plain = OK_PATCH + new.replace("repro_issue", "helpers")
        self.assertEqual(self.tag(patch=plain, log=""), ["wrong_fix"])

    def test_wrong_fix(self):
        self.assertEqual(self.tag(patch=OK_PATCH, log=""), ["wrong_fix"])

    def test_resolved_has_no_tags(self):
        self.assertEqual(self.tag(resolved=True, patch=OK_PATCH), [])

    def test_precedence_order(self):
        log = ("/x/site-packages/pydantic/e.py:1\nE ModuleNotFoundError: No module named 'q'\nSyntaxError: x\n")
        calls = [("get_code_neighbors", {}, None)]
        tags = self.tag(log=log, patch=OTHER_PATCH + OK_PATCH.replace("src/lib/core.py", "tox.ini"),
                        calls=calls, tool_calls=40)
        self.assertEqual(tags, list(tags_sorted(tags)))
        self.assertEqual(tags, ["env_blocked", "bad_edit", "too_much_iteration", "wrong_tool_selection",
                                "understanding_failure", "patch_hygiene"])
        self.assertEqual(score.PRIMARY_TAGS, ["env_blocked", "bad_edit", "too_much_iteration",
                                              "wrong_tool_selection", "tool_format_leak", "understanding_failure", "wrong_fix"])
        self.assertNotIn("patch_hygiene", score.PRIMARY_TAGS)
        self.assertEqual(self.tag(patch=OTHER_PATCH, log="", calls=calls)[0], "wrong_tool_selection")
        self.assertEqual(self.tag(patch=OTHER_PATCH, log="", size=0)[0], "understanding_failure")
        self.assertEqual(self.tag(patch=OTHER_PATCH, log="", tool_calls=40)[0], "too_much_iteration")
        self.assertEqual(self.tag(patch=OTHER_PATCH, log="IndentationError", tool_calls=40)[0], "bad_edit")

    def test_primary_counts_in_fail_tags(self):
        run = make_run(self.runs / "ft", [
            {"id": "t1", "size": 0, "log": ""}, {"id": "t2", "size": 0, "log": ""},
            {"id": "t3", "patch": OK_PATCH, "log": ""}])
        b = parse_block(run_main("show", run, "--no-meta", "--root", self.root))
        self.assertEqual(b["fail_tags"], "understanding_failure=2 wrong_fix=1")


def tags_sorted(tags):
    return sorted(tags, key=score.TAGS.index)


class Meta(Base):
    def meta(self, v="v001"):
        return json.loads((self.root / "automl" / "versions" / v / "meta.json").read_text())

    def test_create_update_replace(self):
        r1 = make_run(self.runs / "dev_1", [{"id": "t1", "resolved": True, "patch": OK_PATCH},
                                            {"id": "t2", "size": 0, "log": ""}])
        r2 = make_run(self.runs / "check_1", [{"id": "t3", "resolved": True, "patch": OK_PATCH}])
        before = sorted(p.name for p in r1.iterdir())
        run_main("show", r1, "--version", "v001", "--tier", "dev", "--root", self.root)
        m = self.meta()
        self.assertEqual((m["version"], len(m["runs"])), ("v001", 1))
        rec = m["runs"][0]
        self.assertEqual((rec["tier"], rec["passed"], rec["n"], rec["pass_ids"]), ("dev", 1, 2, ["t1"]))
        self.assertEqual(rec["fail_tags"], {"understanding_failure": 1})
        self.assertEqual(rec["per_task"]["t2"], {"resolved": False, "primary": "understanding_failure",
                                                 "tags": ["understanding_failure"], "tool_leaks": 0})
        self.assertIsNone(rec["per_task"]["t1"]["primary"])
        # other keys survive; second run appended
        m["human_note"] = "keep me"
        (self.root / "automl" / "versions" / "v001" / "meta.json").write_text(json.dumps(m))
        run_main("show", r2, "--version", "v001", "--tier", "check", "--root", self.root)
        m = self.meta()
        self.assertEqual((len(m["runs"]), m["human_note"]), (2, "keep me"))
        # re-scoring the same dir replaces its record
        (r1 / "task_results.jsonl").write_text(
            json.dumps({"instance_id": "t1", "resolved": False, "agent_patch_size": 0}) + "\n")
        run_main("show", r1, "--version", "v001", "--tier", "dev", "--root", self.root)
        m = self.meta()
        self.assertEqual(len(m["runs"]), 2)
        self.assertEqual([r["n"] for r in m["runs"]], [1, 1])
        self.assertEqual(m["human_note"], "keep me")
        self.assertEqual(before, sorted(p.name for p in r1.iterdir()))  # results dir untouched

    def test_no_meta_flag_and_no_version(self):
        r = make_run(self.runs / "dev_2", [{"id": "t1", "resolved": True, "patch": OK_PATCH}])
        run_main("show", r, "--version", "v002", "--no-meta", "--root", self.root)
        run_main("show", r, "--root", self.root)
        self.assertFalse((self.root / "automl" / "versions").exists())


class Compare(Base):
    def run_of(self, name, outcomes):
        return make_run(self.runs / name, [{"id": t, "resolved": r, "patch": OK_PATCH} for t, r in outcomes.items()])

    def test_wins_losses_majority_ties(self):
        b1 = self.run_of("b1", {"t1": False, "t2": True, "t3": True, "t4": True, "tb": True})
        b2 = self.run_of("b2", {"t1": False, "t2": True, "t3": False, "t4": True})
        b3 = self.run_of("b3", {"t1": True, "t2": True, "t3": False, "t4": True})
        c1 = self.run_of("c1", {"t1": True, "t2": False, "t3": True, "t4": True, "tc": True})
        c2 = self.run_of("c2", {"t1": True, "t2": False, "t3": True, "t4": False})
        # best: t1 F(1/3), t2 T, t3 F(1/3), t4 T, tb only best
        # cand: t1 T, t2 F, t3 T, t4 tie 1/2 -> F
        out = run_main("compare", "--best", b1, b2, b3, "--cand", c1, c2)
        b = parse_block(out)
        self.assertEqual(b["common"], "4")
        self.assertEqual(b["wins"], "2")
        self.assertEqual(b["losses"], "2")
        self.assertEqual(b["net"], "0")
        self.assertEqual(b["win_ids"], "t1,t3")
        self.assertEqual(b["loss_ids"], "t2,t4")

    def test_net_positive(self):
        b = self.run_of("b", {"t1": False})
        c = self.run_of("c", {"t1": True})
        r = parse_block(run_main("compare", "--best", b, "--cand", c))
        self.assertEqual((r["wins"], r["losses"], r["net"]), ("1", "0", "1"))


class CsvOut(Base):
    def test_csv_outputs(self):
        (self.root / "automl" / "results.tsv").write_text(
            "version\tcommit\tdescription\nv000\tabc1234\tbase, with comma\nv001\tdef5678\ttry \"x\"\n")
        d0 = self.tmp / "results" / "automl" / "v000"
        d1 = self.tmp / "results" / "automl" / "v001"
        a = make_run(d0 / "dev_1109_0100", [{"id": "t1", "resolved": True, "patch": OK_PATCH},
                                            {"id": "t2", "size": 0, "log": ""}])
        a_old = make_run(d0 / "dev_1108_0100", [{"id": "t1", "resolved": False, "patch": OK_PATCH, "log": ""}])
        s = make_run(d0 / "smoke_1109_0100", [{"id": "t1", "resolved": True, "patch": OK_PATCH}])
        b = make_run(d1 / "dev_1109_0200", [{"id": "t1", "resolved": False, "patch": OK_PATCH, "log": ""},
                                            {"id": "t3", "resolved": True, "patch": OK_PATCH}])
        for r, v, t in [(a_old, "v000", "dev"), (a, "v000", "dev"), (s, "v000", "smoke"), (b, "v001", "dev")]:
            run_main("show", r, "--version", v, "--tier", t, "--root", self.root)
        run_main("csv", "--root", self.root)
        sb = self.root / "automl" / "scoreboard"

        def rd(name):
            with open(sb / name, newline="") as f:
                return list(csv.reader(f))

        v = rd("versions.csv")
        self.assertEqual(v[0], ["version", "commit", "description"])
        self.assertEqual(v[1], ["v000", "abc1234", "base, with comma"])
        self.assertEqual(v[2][2], 'try "x"')
        runs = rd("runs.csv")
        self.assertEqual(len(runs), 5)
        self.assertEqual(runs[0][:3], ["version", "tier", "results_dir"])
        self.assertNotIn("per_task", runs[0])
        tasks = rd("tasks.csv")
        self.assertEqual(tasks[0], ["task", "v000:dev", "v000:smoke", "v001:dev"])
        rows = {r[0]: r[1:] for r in tasks[1:]}
        self.assertEqual(rows["t1"], ["1", "1", "0"])  # v000 dev latest = dev_1109_0100
        self.assertEqual(rows["t2"], ["0", "", ""])
        self.assertEqual(rows["t3"], ["", "", "1"])
        tags = {r[0]: r[1:] for r in rd("tags.csv")}
        self.assertEqual(rd("tags.csv")[0], ["tag", "v000", "v001"])
        self.assertEqual(tags["understanding_failure"], ["1", "0"])
        self.assertEqual(tags["wrong_fix"], ["0", "1"])

    def test_csv_empty_root(self):
        run_main("csv", "--root", self.root)
        sb = self.root / "automl" / "scoreboard"
        for name in ("versions.csv", "runs.csv", "tasks.csv", "tags.csv"):
            self.assertTrue((sb / name).exists(), name)


class Failures(Base):
    """Registry + review, driven by hand-written meta.json files."""

    def put(self, ver, runs):
        d = self.root / "automl" / "versions" / ver
        d.mkdir(parents=True, exist_ok=True)
        (d / "meta.json").write_text(json.dumps({"version": ver, "runs": runs}))

    @staticmethod
    def mk(tier, name, fails, passes=()):
        pt = {t: {"resolved": False, "primary": p, "tags": tags or ([p] if p else [])}
              for t, p, tags in fails}
        pt.update({t: {"resolved": True, "primary": None, "tags": []} for t in passes})
        return {"tier": tier, "results_dir": f"results/automl/x/{name}", "per_task": pt}

    def classes(self):
        (self.root / "automl" / "task_classes.csv").write_text(
            "task,repo,difficulty,splits,31b_pass/runs,e4b_pass/runs,group\n"
            "fastapi_1,fastapi,easy,-,0/1,0/0,G\nfastapi_2,fastapi,medium,-,0/1,0/0,G\n"
            "rich_3,rich,hard,-,0/1,0/0,G\nrich_4,rich,easy,-,0/1,0/0,G\nrich_5,rich,easy,-,0/1,0/0,G\n")

    def tsv(self):
        return (self.root / "automl" / "failures.tsv").read_text()

    def fail_out(self, *args):
        return run_main("failures", *args, "--root", self.root)

    def basic(self):
        self.classes()
        self.put("v001", [
            self.mk("smoke", "smoke_1109_0100", [("fastapi_1", "wrong_fix", None)]),
            self.mk("dev", "dev_1109_0100", [("fastapi_1", "wrong_fix", ["wrong_fix"])], ["rich_3"]),
            self.mk("dev", "dev_1109_0200", [("rich_3", "too_much_iteration", ["too_much_iteration", "wrong_fix"]),
                                              ("rich_4", "env_blocked", None)], ["fastapi_1"])])
        self.put("v000", [self.mk("dev1", "dev1_1108_0900", [("fastapi_2", None, [])])])

    def test_registry_rows_and_byte_identical_rebuild(self):
        self.basic()
        self.fail_out()
        first = self.tsv()
        rows = [l.split("\t") for l in first.splitlines()]
        self.assertEqual(rows[0], score.FAIL_FIELDS)
        self.assertEqual(len(rows), 1 + 5)
        self.assertEqual(rows[1], ["fastapi_2", "fastapi", "medium", "untagged", "", "v000", "dev1", "dev1_1108_0900", ""])
        self.assertEqual(rows[2][5:8], ["v001", "dev", "dev_1109_0100"])
        self.assertEqual(rows[3], ["rich_3", "rich", "hard", "too_much_iteration", "too_much_iteration,wrong_fix",
                                   "v001", "dev", "dev_1109_0200", ""])
        self.assertEqual([r[0] for r in rows[3:5]], ["rich_3", "rich_4"])  # same run sorted by task
        self.assertEqual(rows[5][6:8], ["smoke", "smoke_1109_0100"])  # tier sorts after dev
        self.fail_out()
        self.assertEqual(first, self.tsv())

    def test_no_write_writes_nothing(self):
        self.basic()
        out = self.fail_out("--no-write")
        self.assertIn("failed_tasks:", out)
        self.assertFalse((self.root / "automl" / "failures.tsv").exists())

    def test_version_scope_latest_dev_family_run_only(self):
        self.basic()
        b = parse_block(self.fail_out("--version", "v001"))
        self.assertEqual(b["scope"], "v001 dev results/automl/x/dev_1109_0200")
        self.assertEqual(b["failed_tasks"], "2 distinct")
        out = self.fail_out("--version", "v000")
        self.assertIn("v000 dev1 results/automl/x/dev1_1108_0900", out)
        self.assertEqual(parse_block(self.fail_out())["scope"], "all versions")
        self.assertEqual(parse_block(self.fail_out())["failed_tasks"], "4 distinct")

    def test_version_without_dev_run_exits_zero(self):
        self.put("v005", [self.mk("smoke", "smoke_1", [("fastapi_1", "wrong_fix", None)])])
        out = self.fail_out("--version", "v005")
        self.assertIn("no dev", out)
        self.assertNotIn("---", out)
        self.assertIn("no dev", self.fail_out("--version", "v404"))

    def test_latest_run_tie_break_by_basename_then_position(self):
        self.put("v001", [self.mk("dev", "dev_1109_0900", [("fastapi_1", "wrong_fix", None)]),
                          self.mk("dev2", "dev2_1109_0100", [("rich_3", "bad_edit", None)]),
                          self.mk("dev", "dev_1109_0900", [("rich_4", "bad_edit", None)])])
        b = parse_block(self.fail_out("--version", "v001", "--no-write"))
        self.assertEqual(b["scope"], "v001 dev results/automl/x/dev_1109_0900")
        self.assertIn("rich_4", self.fail_out("--version", "v001", "--no-write"))  # later position wins

    def test_focus_excludes_env_blocked(self):
        self.put("v001", [self.mk("dev", "dev_1", [("rich_3", "env_blocked", None), ("rich_4", "env_blocked", None),
                                                    ("rich_5", "env_blocked", None), ("fastapi_1", "wrong_fix", None)])])
        out = self.fail_out("--focus", "--no-write")
        self.assertEqual(parse_block(out)["focus_tag"], "wrong_fix")
        self.assertIn("env_blocked (excluded from focus): rich_3, rich_4, rich_5", out)
        self.assertNotIn("focus_tag", self.fail_out("--no-write"))
        self.put("v001", [self.mk("dev", "dev_1", [("rich_3", "env_blocked", None)])])
        out = self.fail_out("--focus", "--no-write")
        self.assertEqual(parse_block(out)["focus_tag"], "none")

    def test_focus_tie_break_by_precedence(self):
        self.put("v001", [self.mk("dev", "dev_1", [
            ("fastapi_1", "wrong_fix", None), ("fastapi_2", "wrong_fix", None),
            ("rich_3", "too_much_iteration", None), ("rich_4", "too_much_iteration", None),
            ("rich_5", "patch_hygiene", None)])])
        self.assertEqual(parse_block(self.fail_out("--focus", "--no-write"))["focus_tag"], "too_much_iteration")

    def test_secondary_tag_line_counts_failed_tasks_with_hygiene(self):
        self.put("v001", [self.mk("dev", "dev_1", [
            ("fastapi_1", "wrong_fix", ["wrong_fix", "patch_hygiene"]), ("fastapi_2", "wrong_fix", ["wrong_fix"]),
            ("rich_3", "bad_edit", ["bad_edit", "patch_hygiene"])], ["rich_4"]),
            self.mk("dev", "dev_2", [("fastapi_1", "wrong_fix", ["wrong_fix", "patch_hygiene"])])])
        out = self.fail_out("--no-write")
        self.assertIn("\nsecondary tags (not primary): patch_hygiene=2 tool_format_leak=0\n", out)
        self.assertNotIn("patch_hygiene ", out.split("secondary tags")[0])  # not a row in the tag table
        out = self.fail_out("--no-write", "--version", "v001")  # latest dev run only: fastapi_1 has it
        self.assertIn("\nsecondary tags (not primary): patch_hygiene=1 tool_format_leak=0\n", out)
        self.assertIn("patch_hygiene=0", run_main("failures", "--no-write", "--root", self.tmp / "empty"))

    def test_share_and_difficulty_counts(self):
        self.classes()
        self.put("v001", [self.mk("dev", "dev_1", [
            ("fastapi_1", "wrong_fix", None), ("fastapi_2", "wrong_fix", None), ("rich_3", "wrong_fix", None),
            ("rich_4", "wrong_fix", None), ("rich_5", "bad_edit", None), ("zzz_9", "bad_edit", None)])])
        out = self.fail_out("--no-write")
        self.assertIn("tag                    tasks  share  easy  med  hard  example_ids", out)
        self.assertIn("wrong_fix              4      0.67   2     1    1     fastapi_1,fastapi_2,rich_3\n", out)
        self.assertIn("bad_edit               2      0.33   1     0    0     rich_5,zzz_9\n", out)
        self.assertLess(out.index("wrong_fix  "), out.index("bad_edit  "))  # tasks desc

    def test_task_counted_once_with_dominant_primary_in_scope(self):
        self.put("v001", [self.mk("dev", "dev_1", [("fastapi_1", "bad_edit", None)]),
                          self.mk("dev", "dev_2", [("fastapi_1", "wrong_fix", None)]),
                          self.mk("dev", "dev_3", [("fastapi_1", "wrong_fix", None)])])
        out = self.fail_out("--no-write")
        self.assertEqual(parse_block(out)["failed_tasks"], "1 distinct")
        self.assertIn("wrong_fix              1      1.00", out)
        self.assertNotIn("bad_edit  ", out)

    def test_persistent_across_three_versions_dominant_tag(self):
        for v, p in [("v001", "wrong_fix"), ("v002", "bad_edit"), ("v003", "wrong_fix")]:
            self.put(v, [self.mk("dev", "dev_1", [("rich_3", p, None), ("rich_4", p, None)]),
                         self.mk("smoke", "smoke_1", [("rich_3", p, None)])])
        self.put("v004", [self.mk("dev", "dev_1", [("rich_4", "wrong_fix", None)])])  # rich_4: 4 versions? no, 4th
        out = self.fail_out("--version", "v001", "--no-write")
        # rich_3: 3 versions, 6 rows (4 wrong_fix, 2 bad_edit); rich_4: 4 versions
        self.assertIn("persistent (failed in >= 3 versions): rich_3 (wrong_fix), rich_4 (wrong_fix)", out)
        self.put("v004", [])
        self.put("v003", [self.mk("dev", "dev_1", [("rich_3", "wrong_fix", None)])])
        out = self.fail_out("--version", "v001", "--no-write")
        self.assertIn("persistent (failed in >= 3 versions): rich_3 (wrong_fix)\n", out + "\n")
        self.assertNotIn("rich_4 (", out)
        self.put("v003", [])
        self.assertTrue(self.fail_out("--no-write").rstrip().endswith("persistent (failed in >= 3 versions): -"))

    def test_empty_root_prints_dashes(self):
        out = self.fail_out("--focus")
        self.assertEqual(parse_block(out)["failed_tasks"], "0 distinct")
        self.assertEqual(parse_block(out)["focus_tag"], "none")
        self.assertIn("env_blocked (excluded from focus): -", out)
        self.assertEqual(self.tsv(), "\t".join(score.FAIL_FIELDS) + "\n")

    def test_missing_task_classes_gives_blank_difficulty(self):
        self.put("v001", [self.mk("dev", "dev_1", [("rich_3", "wrong_fix", None)])])
        self.fail_out()
        row = self.tsv().splitlines()[1].split("\t")
        self.assertEqual(row[:4], ["rich_3", "rich", "", "wrong_fix"])
        self.assertIn("wrong_fix              1      1.00   0     0    0     rich_3", self.fail_out("--no-write"))

    def test_show_version_refreshes_registry_no_meta_does_not(self):
        self.classes()
        r = make_run(self.runs / "dev_1109_0100", [{"id": "t1", "size": 0, "log": ""},
                                                   {"id": "t2", "resolved": True, "patch": OK_PATCH}])
        run_main("show", r, "--version", "v001", "--tier", "dev", "--no-meta", "--root", self.root)
        self.assertFalse((self.root / "automl" / "failures.tsv").exists())
        out = run_main("show", r, "--version", "v001", "--tier", "dev", "--root", self.root)
        self.assertNotIn("failures.tsv", out)
        rows = [l.split("\t") for l in self.tsv().splitlines()]
        self.assertEqual(rows[1][:6], ["t1", "t1", "", "understanding_failure", "understanding_failure", "v001"])
        run_main("show", r, "--root", self.root)  # no --version: registry untouched
        self.assertEqual(len(self.tsv().splitlines()), 2)

    def test_csv_writes_failures_csv(self):
        run_main("csv", "--root", self.root)
        sb = self.root / "automl" / "scoreboard"
        self.assertEqual((sb / "failures.csv").read_text().strip(), ",".join(score.FAIL_FIELDS))
        self.basic()
        run_main("csv", "--root", self.root)
        with open(sb / "failures.csv", newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[0], score.FAIL_FIELDS)
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[3][4], "too_much_iteration,wrong_fix")  # comma-joined tags survive CSV quoting


# A real leak as it appears in results/<run>/logs/<task>.log: ANSI codes, and a terminal wrap in the middle.
LEAK_LOG = ("  \x1b[2m[   5.2s]\x1b[0m \x1b[1;32m\u2705 Agent finished:\x1b[0m \x1b[2m\\<tool_call|>call:run_command"
            "{command:<|\"|>find fastapi -name \x1b[0m\n\x1b[2m\"*openapi*\"<|\"|>}<tool_call|>\x1b[0m\n")


class ToolFormatLeak(Base):
    def test_count_leaks(self):
        self.assertEqual(score.count_leaks(LEAK_LOG), 1)
        self.assertEqual(score.count_leaks(LEAK_LOG * 4), 4)
        self.assertEqual(score.count_leaks(""), 0)
        self.assertEqual(score.count_leaks("all good, called run_command natively"), 0)
        # marker split by a line wrap, ANSI between the pieces
        self.assertEqual(score.count_leaks("x call:read_f\x1b[0m\nile{path:1}"), 1)
        # no call:name{ part: fall back to the open marker, then to pairs of close markers
        self.assertEqual(score.count_leaks("<|tool_call> junk <|tool_call> junk"), 2)
        self.assertEqual(score.count_leaks("<tool_call|> junk <tool_call|>"), 1)

    def test_primary_on_empty_patch_with_budget_left(self):
        self.assertEqual(self.tag(size=0, log="", runlog=LEAK_LOG * 2), ["tool_format_leak"])
        res = score.score_run(make_run(self.runs / "p", [{"id": "t1", "size": 0, "log": "", "runlog": LEAK_LOG * 2}]),
                              self.root)
        t = res["tasks"][0]
        self.assertEqual((t["primary"], t["tool_leaks"]), ("tool_format_leak", 2))
        self.assertEqual(res["fail_tags"], {"tool_format_leak": 1})

    def test_trace_assistant_text_counts(self):
        self.assertEqual(self.tag(size=0, log="", agent_text="<tool_call|>call:run_command{command:ls}<tool_call|>"),
                         ["tool_format_leak"])

    def test_no_leak_stays_understanding_failure(self):
        self.assertEqual(self.tag(size=0, log="", runlog="clean log"), ["understanding_failure"])

    def test_secondary_when_budget_used_or_patch_present(self):
        self.assertEqual(self.tag(size=0, log="", runlog=LEAK_LOG, tool_calls=28),
                         ["too_much_iteration", "tool_format_leak"])
        self.assertEqual(self.tag(size=0, log="", runlog=LEAK_LOG, dur=480.0),
                         ["too_much_iteration", "tool_format_leak"])
        self.assertEqual(self.tag(patch=OK_PATCH, log="", runlog=LEAK_LOG), ["wrong_fix", "tool_format_leak"])
        self.assertEqual(self.tag(patch=OTHER_PATCH, log="", runlog=LEAK_LOG),
                         ["understanding_failure", "tool_format_leak"])

    def test_earlier_primary_wins_over_primary_leak(self):
        calls = [("get_code_neighbors", {}, None)]
        self.assertEqual(self.tag(size=0, log="", runlog=LEAK_LOG, calls=calls),
                         ["wrong_tool_selection", "tool_format_leak"])
        self.assertEqual(self.tag(size=0, log="IndentationError", runlog=LEAK_LOG),
                         ["bad_edit", "tool_format_leak"])

    def test_resolved_never_tagged(self):
        res = score.score_run(make_run(self.runs / "r", [
            {"id": "t1", "resolved": True, "patch": OK_PATCH, "runlog": LEAK_LOG}]), self.root)
        self.assertEqual((res["tasks"][0]["tags"], res["tasks"][0]["primary"], res["tasks"][0]["tool_leaks"]),
                         ([], None, 1))

    def test_show_tasks_meta_and_registry(self):
        run = make_run(self.runs / "dev_1109_0700", [
            {"id": "t1", "size": 0, "log": "", "runlog": LEAK_LOG * 3},
            {"id": "t2", "patch": OK_PATCH, "log": "", "runlog": LEAK_LOG}])
        out = run_main("show", run, "--version", "v001", "--tier", "dev", "--tasks", "--root", self.root)
        self.assertEqual(parse_block(out)["fail_tags"], "tool_format_leak=1 wrong_fix=1")
        hdr = out.split("\n\n", 1)[1].splitlines()
        self.assertIn("leaks", hdr[0])
        row = {l.split()[0]: l.split() for l in hdr[1:]}
        self.assertEqual(row["t1"][-3:], ["tool_format_leak", "3", "tool_format_leak"])
        self.assertEqual(row["t2"][-2:], ["1", "wrong_fix,tool_format_leak"])
        meta = json.loads((self.root / "automl" / "versions" / "v001" / "meta.json").read_text())
        self.assertEqual(meta["runs"][0]["per_task"]["t1"]["tool_leaks"], 3)
        self.assertEqual(meta["runs"][0]["fail_tags"], {"tool_format_leak": 1, "wrong_fix": 1})
        tsv = [l.split("\t") for l in (self.root / "automl" / "failures.tsv").read_text().splitlines()]
        self.assertEqual(tsv[0][-1], "tool_leaks")
        self.assertEqual([r[-1] for r in tsv[1:]], ["3", "1"])
        fo = run_main("failures", "--no-write", "--root", self.root)
        self.assertIn("secondary tags (not primary): patch_hygiene=0 tool_format_leak=1", fo)
        self.assertIn("tool_format_leak", fo.split("secondary tags")[0])  # primary row in the tag table
        self.assertNotIn("leaked text", out)  # only counts are stored


class NoGoldLeak(Base):
    def test_no_gold_text_in_any_output(self):
        run = make_run(self.runs / "dev_1109_0300", [
            {"id": "t1", "patch": OTHER_PATCH, "log": ""}, {"id": "t2", "patch": OK_PATCH, "log": ""}])
        outs = [run_main("show", run, "--version", "v003", "--tier", "dev", "--tasks", "--root", self.root)]
        run_main("csv", "--root", self.root)
        files = list((self.root / "automl").rglob("*.*"))
        self.assertTrue(files)
        texts = outs + [p.read_text() for p in files if p.is_file()]
        for t in texts:
            self.assertNotIn(GOLD_MARK, t)
        self.assertNotIn(GOLD_MARK, repr(score.gold_paths(self.root)))


def tp(*lines, path="tests/test_x.py"):
    body = "".join(f"+{x}\n" for x in lines)
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +1 @@\n{body}"


class StaticEnvBlocked(Base):
    """env_blocked from the task's test_patch imports vs data/wheels, whatever the agent did."""

    def setUp(self):
        super().setUp()
        self.wheels = self.root / "data" / "wheels"
        self.wheels.mkdir()
        for w in ("pyyaml-6.0-py3-none-any.whl", "Dirty.Equals-0.1-py3-none-any.whl", "pytest-9.0-py3-none-any.whl"):
            (self.wheels / w).write_text("")

    def set_tasks(self, patch_for):
        (self.root / "data" / "tasks.jsonl").write_text("".join(
            json.dumps({"instance_id": i, "repo": "o/fastapi", "patch": GOLD, "test_patch": t}) + "\n"
            for i, t in patch_for.items()))

    def test_missing_wheel_blocks_even_with_empty_patch_and_no_log(self):
        self.set_tasks({"t1": tp("import pytest", "from sqlmodel import Session")})
        res = score.score_run(make_run(self.runs / "a", [{"id": "t1", "size": 0}]), self.root)
        self.assertEqual(res["tasks"][0]["primary"], "env_blocked")
        self.assertEqual(res["fail_tags"], {"env_blocked": 1})

    def test_ok_when_stdlib_repo_root_aliases_and_wheels(self):
        self.set_tasks({"t1": tp("import os, sys", "from fastapi.testclient import TestClient", "import yaml",
                                 "from dirty_equals import IsStr", "from tests.utils import x",
                                 "from . import conftest", "    import pytest as pt", "from pydantic_core import x"),
                        "t2": tp("# from nothing import x", "x = 1  # import foo")})
        (self.wheels / "pydantic_core-2.0-cp312-x.whl").write_text("")
        run = make_run(self.runs / "b", [{"id": "t1", "size": 0}, {"id": "t2", "size": 0}])
        for t in score.score_run(run, self.root)["tasks"]:
            self.assertNotEqual(t["primary"], "env_blocked", t["id"])

    def test_only_added_python_lines_count(self):
        self.set_tasks({"t1": "diff --git a/docs/a.md b/docs/a.md\n+import sqlmodel\n" + tp("pass")
                        + " from zzz import y\n-from qqq import z\n+prose: from the user\n"})
        self.assertEqual(score.StaticEnv(self.root).missing("t1"), [])

    def test_unblocks_when_wheel_added_and_resolved_never_tagged(self):
        self.set_tasks({"t1": tp("import sqlmodel"), "t2": tp("import sqlmodel")})
        run = make_run(self.runs / "c", [{"id": "t1", "size": 0}, {"id": "t2", "resolved": True, "patch": OK_PATCH}])
        by = {t["id"]: t for t in score.score_run(run, self.root)["tasks"]}
        self.assertEqual(by["t1"]["primary"], "env_blocked")
        self.assertEqual(by["t2"]["tags"], [])
        (self.wheels / "sqlmodel-0.1-py3-none-any.whl").write_text("")
        by = {t["id"]: t for t in score.score_run(run, self.root)["tasks"]}
        self.assertNotEqual(by["t1"]["primary"], "env_blocked")

    def test_no_wheels_dir_or_no_test_patch_means_not_blocked(self):
        self.set_tasks({"t1": tp("import sqlmodel")})
        for f in self.wheels.iterdir():
            f.unlink()
        self.wheels.rmdir()
        self.assertEqual(score.StaticEnv(self.root).missing("t1"), [])
        self.assertEqual(score.StaticEnv(self.root).missing("nope"), [])

    def test_result_cached_per_task(self):
        self.set_tasks({"t1": tp("import sqlmodel")})
        e = score.StaticEnv(self.root)
        self.assertEqual(e.missing("t1"), ["sqlmodel"])
        (self.root / "data" / "tasks.jsonl").write_text("")
        self.assertEqual(e.missing("t1"), ["sqlmodel"])

    def test_test_patch_content_not_in_output(self):
        self.set_tasks({"t1": tp("import sqlmodel", "SECRET_TEST_LINE = 1")})
        run = make_run(self.runs / "dev_1109_0301", [{"id": "t1", "size": 0}])
        out = run_main("show", run, "--version", "v003", "--tier", "dev", "--tasks", "--root", self.root)
        self.assertNotIn("SECRET_TEST_LINE", out)
        self.assertNotIn("sqlmodel", out)


COLLECT_NAME = ("==== ERRORS ====\n___ ERROR collecting tests/test_a.py ___\nE   NameError: name 'foo' is not defined\n"
                "!!! Interrupted: 1 error during collection !!!\nERROR tests/test_a.py - NameError: name 'foo' is not defined\n")


class CollectionBadEdit(Base):
    def test_collection_errors_with_patch_are_bad_edit(self):
        for log in (COLLECT_NAME,
                    "1 errors during collection\nE   AttributeError: module 'fastapi' has no attribute 'x'\n",
                    "ERROR tests/test_a.py - NameError: name 'q' is not defined\n",
                    "errors during collection\nE   ImportError: cannot import name 'x' from 'fastapi.routing' (/w/f.py)\n",
                    "errors during collection\nE   ModuleNotFoundError: No module named 'fastapi.newmod'\n",
                    "ERROR tests/t.py - SyntaxError: invalid syntax\n"):
            self.assertEqual(self.tag(log=log, patch=OK_PATCH), ["bad_edit"], log)

    def test_ranked_before_later_primaries(self):
        tags = self.tag(log=COLLECT_NAME, patch=OTHER_PATCH, tool_calls=40)
        self.assertEqual(tags[:2], ["bad_edit", "too_much_iteration"])

    def test_empty_patch_is_not_bad_edit(self):
        self.assertNotIn("bad_edit", self.tag(log=COLLECT_NAME, size=0))

    def test_failing_assertion_is_not_bad_edit(self):
        log = ("FAILED tests/test_a.py::test_x - AssertionError: assert 1 == 2\nE   AssertionError: boom\n"
               "1 failed in 0.1s\n")
        self.assertEqual(self.tag(log=log, patch=OK_PATCH), ["wrong_fix"])

    def test_runtime_name_error_without_collection_is_not_bad_edit(self):
        log = "E   NameError: name 'z' is not defined\nFAILED tests/test_a.py::test_x - NameError\n"
        self.assertNotIn("bad_edit", self.tag(log=log, patch=OK_PATCH))

    def test_foreign_import_error_is_env_not_bad_edit(self):
        log = "errors during collection\nE   ModuleNotFoundError: No module named 'sqlmodel'\n"
        tags = self.tag(log=log, patch=OK_PATCH)
        self.assertEqual(tags[0], "env_blocked")
        self.assertNotIn("bad_edit", tags)


@unittest.skipUnless((REAL_ROOT / "results/automl/v000/smoke_1109_0514").is_dir(), "real smoke dir missing")
class RealSmoke(unittest.TestCase):
    def test_smoke_0514(self):
        d = REAL_ROOT / "results/automl/v000/smoke_1109_0514"
        res = score.score_run(d, REAL_ROOT)
        self.assertEqual((res["passed"], res["n"], res["pass_ids"]), (1, 3, ["requests_7315"]))
        by = {t["id"]: t for t in res["tasks"]}
        self.assertEqual(by["fastapi_14459"]["primary"], "env_blocked")
        self.assertEqual(by["rich_3506"]["primary"], "too_much_iteration")
        out = run_main("show", d, "--no-meta", "--root", REAL_ROOT)
        self.assertEqual(parse_block(out)["version"], "v000")
        self.assertEqual(parse_block(out)["passed"], "1")


if __name__ == "__main__":
    unittest.main()
