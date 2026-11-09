import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parents[1]
REAL_ROOT = TOOLS.parents[1]
sys.path.insert(0, str(TOOLS))
import langfuse_upload as lu  # noqa: E402

GOLD_MARK = "GOLD_SECRET_BODY_LINE"
TEST_PATCH_MARK = "HIDDEN_TEST_PATCH_BODY"
GOLD = f"diff --git a/src/lib/core.py b/src/lib/core.py\n--- a/src/lib/core.py\n+++ b/src/lib/core.py\n@@ -1 +1 @@\n-x\n+{GOLD_MARK}\n"
TEST_PATCH = f"--- a/tests/test_core.py\n+++ b/tests/test_core.py\n@@ -1 +1 @@\n-x\n+{TEST_PATCH_MARK}\n"
OK_PATCH = "diff --git a/src/lib/core.py b/src/lib/core.py\n--- a/src/lib/core.py\n+++ b/src/lib/core.py\n@@ -1 +1 @@\n-a\n+b\n"
SYSTEM_MARK = "SYSTEM_PROMPT_MARK"
ISSUE = "ISSUE_" + "i" * 9000
LONG_OUT = "O" * 5000


# ---------- fake Langfuse client ----------

class FakeObs:
    def __init__(self, client, kw, parent=None, trace_id=None):
        self.client, self.kw, self.parent = client, dict(kw), parent
        self.trace_id = trace_id or (parent.trace_id if parent else None)
        self.children, self.ended = [], False
        client.observations.append(self)

    def start_observation(self, **kw):
        o = FakeObs(self.client, kw, self, None)
        self.children.append(o)
        return o

    def update(self, **kw):
        self.kw.update(kw)
        return self

    def end(self):
        self.ended = True

    def score_trace(self, **kw):
        self.client.scores.append(dict(kw, trace_id=self.trace_id))


class FakeClient:
    def __init__(self, fail_on=()):
        self.observations, self.scores, self.flushed, self.fail_on = [], [], 0, set(fail_on)

    @staticmethod
    def create_trace_id(*, seed=None):
        return hashlib.sha256(seed.encode()).digest()[:16].hex()

    def start_observation(self, **kw):
        if kw["name"] in self.fail_on:
            raise RuntimeError("boom")
        return FakeObs(self, kw, None, kw["trace_context"]["trace_id"])

    def get_trace_url(self, *, trace_id=None):
        return f"http://lf.test/trace/{trace_id}"

    def flush(self):
        self.flushed += 1

    def roots(self):
        return [o for o in self.observations if o.parent is None]

    def root(self, name):
        return next(o for o in self.roots() if o.kw["name"] == name)

    def dump(self):
        return json.dumps([o.kw for o in self.observations] + self.scores, default=str)


class FakePropagate:
    def __init__(self):
        self.calls = []

    @contextlib.contextmanager
    def __call__(self, **kw):
        self.calls.append(kw)
        yield


# ---------- synthetic run ----------

def step(i, calls=None, obs=None, msg=None, **extra):
    s = {"step_id": i, "source": "agent", "model_name": "gemma4:31b",
         "metrics": {"prompt_tokens": 100, "completion_tokens": 10, "cached_tokens": 50}}
    if calls:
        s["tool_calls"] = [{"tool_call_id": f"c{i}{j}", "function_name": n, "arguments": a} for j, (n, a) in enumerate(calls)]
    if obs is not None:
        s["observation"] = {"content": obs}
    if msg:
        s["message"] = msg
    s.update(extra)
    return s


def make_env(tmp):
    root = Path(tmp) / "repo"
    (root / "data").mkdir(parents=True)
    rows = [{"instance_id": t, "repo": "x/y", "patch": GOLD, "test_patch": TEST_PATCH, "problem_statement": ISSUE,
             "hints_text": ""} for t in ("fastapi_1", "rich_2", "requests_3")]
    (root / "data" / "tasks.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    run = root / "results" / "automl" / "v001" / "dev_0101_0000"
    for sub in ("patches", "test_outputs", "traces"):
        (run / sub).mkdir(parents=True)
    (run / "command.txt").write_text("swegemma eval --max-tool-calls 28 --max-time-minutes 8 --task-ids x\n")
    res = [("fastapi_1", True, len(OK_PATCH), 60, 4), ("rich_2", False, 0, 90, 3), ("requests_3", False, len(OK_PATCH), 30, 2)]
    (run / "task_results.jsonl").write_text("\n".join(json.dumps(
        {"instance_id": t, "repo": "x/y", "resolved": r, "agent_patch_size": sz, "test_exit_code": 0 if r else 1,
         "duration_seconds": d, "error": None, "tool_calls": n}) for t, r, sz, d, n in res) + "\n")
    (run / "patches" / "fastapi_1.patch").write_text(OK_PATCH + "x" * 9000)
    (run / "patches" / "requests_3.patch").write_text(OK_PATCH)
    (run / "test_outputs" / "fastapi_1.log").write_text("L" * 3000 + "TAIL_END")
    steps1 = [
        {"step_id": 1, "source": "system", "message": SYSTEM_MARK},
        {"step_id": 2, "source": "user", "message": "task prompt: " + ISSUE[:100]},
        step(3, [("run_command", {"command": "ls"}), ("read_file", {"filepath": "a.py"})], LONG_OUT),
        step(4, [("edit_file", {"filepath": "src/lib/core.py", "old_string": "a", "new_string": "b"})],
             '{"status": "error", "error_message": "nope"}', reasoning_content="THINK_TEXT"),
        step(5, [("run_command", {"command": "pytest -q t"})], '{"status": "ok", "stdout": "", "exit_code": 1}'),
        step(6, msg="all done"),
    ]
    steps2 = [{"step_id": 1, "source": "system", "message": SYSTEM_MARK}, {"step_id": 2, "source": "user", "message": "p"},
              step(3, [("run_command", {"command": "ls"})], '{"status": "ok", "exit_code": 0}')]
    (run / "traces" / "trace_fastapi_1.json").write_text(json.dumps({"steps": steps1}))
    (run / "traces" / "trace_rich_2.json").write_text(json.dumps({"steps": steps2}))
    (run / "traces" / "trace_requests_3.json").write_text(json.dumps({"steps": steps2}))
    return root, run


class UploadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root, self.run = make_env(self.tmp)

    def go(self, client=None, run=None, **kw):
        client, prop = client or FakeClient(), FakePropagate()
        out = io.StringIO()
        args = dict(version="v001", tier="dev", root=self.root, client=client, propagate=prop, out=out)
        args.update(kw)
        res = lu.upload(run or self.run, **args)
        return client, prop, out.getvalue(), res

    def test_names_and_deterministic_ids(self):
        c1, _, _, _ = self.go()
        names = sorted(o.kw["name"] for o in c1.roots())
        self.assertEqual(names, sorted(["solve-fastapi_1", "solve-rich_2", "solve-requests_3", "run-summary-v001-dev"]))
        c2, _, _, _ = self.go()
        for n in names:
            self.assertEqual(c1.root(n).trace_id, c2.root(n).trace_id)
        want = hashlib.sha256(b"v001:dev:dev_0101_0000:fastapi_1").digest()[:16].hex()
        self.assertEqual(c1.root("solve-fastapi_1").trace_id, want)
        other = self.run.with_name("dev_0202_0000")
        shutil.copytree(self.run, other)
        c3, _, _, _ = self.go(run=other)
        self.assertNotEqual(c1.root("solve-fastapi_1").trace_id, c3.root("solve-fastapi_1").trace_id)
        self.assertEqual(len({o.trace_id for o in c1.roots()}), 4)

    def test_tags_session_env(self):
        _, prop, _, _ = self.go()
        by = {p["trace_name"]: p for p in prop.calls}
        self.assertEqual(by["solve-fastapi_1"]["tags"], ["v001", "dev", "fastapi", "resolved"])
        self.assertEqual(by["solve-rich_2"]["tags"], ["v001", "dev", "rich", "failed", "understanding_failure"])
        self.assertEqual(by["solve-requests_3"]["tags"][-2:], ["failed", "wrong_fix"])
        for p in prop.calls:
            self.assertEqual(p["session_id"], "v001-dev-dev_0101_0000")
            self.assertEqual(p["environment"], "autoresearch")
        _, prop2, _, _ = self.go(session="S1", env="other")
        self.assertEqual({p["session_id"] for p in prop2.calls}, {"S1"})
        self.assertEqual({p["environment"] for p in prop2.calls}, {"other"})
        self.assertEqual(by["run-summary-v001-dev"]["tags"], ["v001", "dev", "run-summary"])

    def test_metadata(self):
        c, prop, _, _ = self.go()
        m = c.root("solve-fastapi_1").kw["metadata"]
        self.assertEqual((m["version"], m["tier"], m["model"], m["backend"]), ("v001", "dev", "gemma4:31b", lu.BACKEND))
        self.assertEqual((m["budget_calls"], m["budget_min"]), ("28", "8.0"))
        self.assertEqual(m["results_dir"], "results/automl/v001/dev_0101_0000")
        self.assertTrue(m["test_log_tail"].endswith("TAIL_END"))
        self.assertEqual(len(m["test_log_tail"]), 1500)
        self.assertEqual(c.root("solve-rich_2").kw["metadata"]["test_log_tail"], "")
        summ = c.root("run-summary-v001-dev").kw["metadata"]
        self.assertEqual((summ["passed"], summ["n"]), (1, 3))
        self.assertEqual(summ["fail_tags"], {"understanding_failure": 1, "wrong_fix": 1})
        self.assertIn("mean_min", summ)

    def test_scores(self):
        c, _, _, _ = self.go()
        def sc(name):
            return {s["name"]: s for s in c.scores if s["trace_id"] == c.root(name).trace_id}
        s1, s2 = sc("solve-fastapi_1"), sc("solve-rich_2")
        want = {"resolved": "BOOLEAN", "failure_tag": "CATEGORICAL", "made_edit": "BOOLEAN", "budget_exhausted": "BOOLEAN",
                "n_tool_calls": "NUMERIC", "minutes": "NUMERIC", "calls_before_edit": "NUMERIC"}
        self.assertEqual({k: v["data_type"] for k, v in s1.items()}, want)
        self.assertEqual((s1["resolved"]["value"], s1["failure_tag"]["value"], s1["made_edit"]["value"]), (1.0, "none", 1.0))
        self.assertEqual(s1["calls_before_edit"]["value"], 2.0)  # edit_file is the 3rd call (index 2)
        self.assertEqual(s1["n_tool_calls"]["value"], 4.0)
        self.assertEqual((s2["resolved"]["value"], s2["failure_tag"]["value"], s2["made_edit"]["value"]),
                         (0.0, "understanding_failure", 0.0))
        self.assertEqual(s2["failure_tag"]["comment"], "understanding_failure")
        self.assertNotIn("calls_before_edit", s2)
        self.assertEqual(s2["budget_exhausted"]["value"], 0.0)
        ps = sc("run-summary-v001-dev")
        self.assertEqual(set(ps), {"pass_rate"})
        self.assertEqual((ps["pass_rate"]["data_type"], round(ps["pass_rate"]["value"], 3)), ("NUMERIC", 0.333))

    def test_budget_exhausted_score(self):
        rows = [json.loads(x) for x in (self.run / "task_results.jsonl").read_text().splitlines()]
        rows[0]["tool_calls"] = 28
        rows[1]["duration_seconds"] = 0.95 * 8 * 60
        (self.run / "task_results.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        c, _, _, _ = self.go()
        be = {s["trace_id"]: s["value"] for s in c.scores if s["name"] == "budget_exhausted"}
        self.assertEqual(be[c.root("solve-fastapi_1").trace_id], 1.0)
        self.assertEqual(be[c.root("solve-rich_2").trace_id], 1.0)
        self.assertEqual(be[c.root("solve-requests_3").trace_id], 0.0)

    def test_nesting(self):
        c, _, _, _ = self.go()
        root = c.root("solve-fastapi_1")
        self.assertEqual(root.kw["as_type"], "agent")
        gens = root.children
        self.assertEqual(len(gens), 4)  # agent steps 3..6
        self.assertTrue(all(g.kw["as_type"] == "generation" and g.kw["model"] == "gemma4:31b" for g in gens))
        self.assertEqual([len(g.children) for g in gens], [2, 1, 1, 0])
        self.assertTrue(all(t.kw["as_type"] == "tool" for g in gens for t in g.children))
        self.assertEqual([t.kw["name"] for t in gens[0].children], ["run_command", "read_file"])
        self.assertEqual(gens[0].kw["usage_details"], {"input": 100, "output": 10, "input_cached_tokens": 50})
        self.assertEqual(json.loads(gens[0].children[0].kw["input"]), {"command": "ls"})
        self.assertEqual(gens[3].kw["output"], "all done")
        self.assertTrue(all(o.ended for o in c.observations))
        self.assertEqual(len([o for o in c.observations if o.kw["as_type"] == "generation"]), 4 + 1 + 1)

    def test_levels_and_thinking(self):
        c, _, _, _ = self.go()
        gens = c.root("solve-fastapi_1").children
        lv = [[t.kw["level"] for t in g.children] for g in gens]
        self.assertEqual(lv, [["DEFAULT", "DEFAULT"], ["ERROR"], ["ERROR"], []])  # error status, then exit_code 1
        self.assertEqual(gens[1].kw["metadata"]["thinking"], "THINK_TEXT")
        self.assertNotIn("thinking", gens[0].kw["metadata"])

    def test_truncation(self):
        c, _, _, _ = self.go()
        root = c.root("solve-fastapi_1")
        self.assertEqual(len(root.kw["input"]), 8000)
        self.assertEqual(len(root.kw["output"]), 8000)
        self.assertEqual(root.kw["output"][: len(OK_PATCH)], OK_PATCH)
        gens = root.children
        self.assertEqual(len(gens[0].children[0].kw["output"]), 2000)
        self.assertLessEqual(len(gens[1].kw["input"]), 2000)
        self.assertTrue(gens[0].kw["input"].startswith("task prompt:"))
        self.assertEqual(c.root("solve-rich_2").kw["output"], "(no patch)")

    def test_privacy(self):
        c, prop, out, _ = self.go()
        blob = c.dump() + json.dumps(prop.calls) + out
        for bad in (GOLD_MARK, TEST_PATCH_MARK, SYSTEM_MARK):
            self.assertNotIn(bad, blob)
        _, _, dry, _ = self.go(dry_run=True)
        for bad in (GOLD_MARK, TEST_PATCH_MARK, SYSTEM_MARK):
            self.assertNotIn(bad, dry)
        self.assertIn("ISSUE_", c.root("solve-rich_2").kw["input"])  # issue text is allowed

    def test_one_failure_does_not_stop_others(self):
        c = FakeClient(fail_on={"solve-rich_2"})
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            c, _, out, (ok, total) = self.go(client=c)
        self.assertEqual((ok, total), (3, 4))
        self.assertIn("rich_2 upload failed", err.getvalue())
        self.assertIn("uploaded 3 traces", out)
        self.assertEqual(c.flushed, 1)
        self.assertIn("fastapi_1 resolved none http://lf.test/trace/", out)
        self.assertIn("requests_3 FAILED wrong_fix http://lf.test/trace/", out)
        self.assertNotIn("rich_2", out)

    def test_limit(self):
        c, _, _, _ = self.go(limit=1)
        self.assertEqual(len(c.roots()), 2)  # 1 task + summary
        self.assertEqual(c.root("run-summary-v001-dev").kw["metadata"]["limit"], 1)

    def test_missing_optional_files(self):
        shutil.rmtree(self.run / "patches")
        shutil.rmtree(self.run / "traces")
        shutil.rmtree(self.run / "test_outputs")
        c, _, _, (ok, total) = self.go()
        self.assertEqual((ok, total), (4, 4))
        self.assertEqual(c.root("solve-fastapi_1").children, [])


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root, self.run = make_env(self.tmp)
        base = ["--version", "v001", "--tier", "dev", "--root", str(self.root)]
        self.args = [str(self.run)] + base

    def run_main(self, extra=(), env=None, client=None):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env or {}, clear=True), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            rc = lu.main(self.args + list(extra), client=client)
        return rc, out.getvalue(), err.getvalue()

    def test_no_keys_skips_with_exit_0(self):
        rc, out, err = self.run_main()
        self.assertEqual((rc, out), (0, ""))
        self.assertEqual(err.strip(), "langfuse: no keys, skipping")

    def test_env_file_keys_are_loaded_not_printed(self):
        (self.root / ".env").write_text('LANGFUSE_PUBLIC_KEY="pk-SECRETPUB"\nLANGFUSE_SECRET_KEY=sk-SECRETSEC\n'
                                        "LANGFUSE_BASE_URL=http://lf.test\n")
        env = {}
        with mock.patch.dict(os.environ, env, clear=True):
            lu.load_env(self.root)
            self.assertTrue(lu.have_keys())
            self.assertEqual(os.environ["LANGFUSE_HOST"], "http://lf.test")
            self.assertEqual(os.environ["LANGFUSE_PUBLIC_KEY"], "pk-SECRETPUB")
        c = FakeClient()
        with mock.patch.object(lu, "default_propagate", FakePropagate()):
            rc, out, err = self.run_main(env={"X": "1"}, client=c)
        self.assertEqual(rc, 0)
        self.assertNotIn("SECRET", out + err)
        self.assertIn("uploaded 4 traces", out)

    def test_dry_run_without_keys_sends_nothing(self):
        c = FakeClient()
        rc, out, err = self.run_main(["--dry-run"], client=c)
        self.assertEqual(rc, 0)
        self.assertEqual((c.observations, c.scores, c.flushed), ([], [], 0))
        self.assertNotIn("no keys", err)
        self.assertIn("DRY RUN", out)
        self.assertIn("solve-fastapi_1", out)
        self.assertIn("tags=v001,dev,rich,failed,understanding_failure", out)
        self.assertIn("run-summary-v001-dev", out)
        self.assertIn("failure_tag=understanding_failure", out)
        self.assertIn("generations=4 tools=4", out)

    def test_all_uploads_failing_exits_1(self):
        c = FakeClient(fail_on={"solve-fastapi_1", "solve-rich_2", "solve-requests_3", "run-summary-v001-dev"})
        with contextlib.redirect_stderr(io.StringIO()):
            rc, _, _ = self.run_main(client=c)
        self.assertEqual(rc, 1)

    def test_real_smoke_dir_dry_run(self):
        real = REAL_ROOT / "results" / "automl" / "v000" / "smoke_1109_0514"
        if not real.is_dir():
            self.skipTest("smoke_1109_0514 not present")
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=True), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = lu.main([str(real), "--version", "v000", "--tier", "smoke", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("DRY RUN", out.getvalue())
        self.assertIn("solve-", out.getvalue())
        self.assertIn("run-summary-v000-smoke", out.getvalue())


if __name__ == "__main__":
    unittest.main()
