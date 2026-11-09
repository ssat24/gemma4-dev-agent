import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1]
ROOT = TOOLS.parents[1]
SCRIPT = TOOLS / "make_split.py"
CSV = ROOT / "automl" / "task_classes.csv"
GROUPS = ["TEACHER_SOLVED", "E4B_SOLVED", "HARD_31B_FAILS", "UNTESTED"]


def run(*args):
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), *args], capture_output=True, text=True, cwd=tempfile.gettempdir()
    )


class MakeSplitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.out = cls.dir / "split.json"
        r = run("--csv", str(CSV), "--out", str(cls.out))
        assert r.returncode == 0, r.stderr
        cls.stdout = r.stdout
        cls.data = json.loads(cls.out.read_text())
        cls.t = cls.data["tiers"]
        cls.group = cls.data["task_group"]
        cls.repo = cls.data["task_repo"]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def count(self, tier, group, repo=None):
        return sum(
            1 for x in self.t[tier] if self.group[x] == group and (repo is None or self.repo[x] == repo)
        )

    def test_sizes(self):
        self.assertEqual([len(self.t[k]) for k in ("smoke", "dev", "check", "reserve")], [3, 24, 30, 75])

    def test_group_quotas(self):
        want = {
            "dev": (16, 4, 4, 0),
            "check": (16, 4, 6, 4),
            "reserve": (0, 0, 24, 51),
        }
        for tier, q in want.items():
            self.assertEqual(tuple(self.count(tier, g) for g in GROUPS), q, tier)
        self.assertEqual(tuple(self.count("smoke", g) for g in GROUPS), (0, 3, 0, 0))

    def test_repo_spread(self):
        for repo, d, c in (("fastapi", 9, 10), ("rich", 5, 5), ("requests", 1, 2)):
            nd, nc = self.count("dev", "TEACHER_SOLVED", repo), self.count("check", "TEACHER_SOLVED", repo)
            self.assertEqual(nd + nc, d + c)
            self.assertLessEqual(abs(nd - nc), 1, repo)
        for repo in ("fastapi", "rich", "requests"):
            self.assertGreaterEqual(self.count("dev", "HARD_31B_FAILS", repo), 1)
            self.assertGreaterEqual(self.count("check", "HARD_31B_FAILS", repo), 1)

    def test_disjoint_partition(self):
        dev, check, reserve = (set(self.t[k]) for k in ("dev", "check", "reserve"))
        self.assertFalse(dev & check)
        self.assertFalse(dev & reserve)
        self.assertFalse(check & reserve)
        self.assertEqual(dev | check | reserve, set(self.group))
        self.assertEqual(len(self.group), 129)

    def test_smoke_and_forced(self):
        self.assertEqual(self.t["smoke"], sorted(["requests_7315", "fastapi_14459", "rich_3506"]))
        self.assertTrue(set(self.t["smoke"]) <= set(self.t["dev"]))
        self.assertIn("httpx_3672", self.t["check"])
        for tier in ("smoke", "dev", "check", "reserve"):
            self.assertEqual(self.t[tier], sorted(self.t[tier]))

    def test_table_output(self):
        for word in ("smoke", "dev", "check", "reserve", "TOTAL", "wrote"):
            self.assertIn(word, self.stdout)

    def test_determinism(self):
        out2 = self.dir / "split2.json"
        self.assertEqual(run("--csv", str(CSV), "--out", str(out2)).returncode, 0)
        self.assertEqual(self.out.read_bytes(), out2.read_bytes())

    def test_seed_changes_result(self):
        out2 = self.dir / "split_seed.json"
        self.assertEqual(run("--csv", str(CSV), "--out", str(out2), "--seed", "1").returncode, 0)
        self.assertNotEqual(self.t, json.loads(out2.read_text())["tiers"])

    def test_refuse_overwrite(self):
        before = self.out.read_bytes()
        r = run("--csv", str(CSV), "--out", str(self.out))
        self.assertEqual(r.returncode, 1)
        self.assertIn("--force", r.stderr)
        self.assertEqual(self.out.read_bytes(), before)
        self.assertEqual(run("--csv", str(CSV), "--out", str(self.out), "--force").returncode, 0)
        self.assertEqual(self.out.read_bytes(), before)

    def test_bad_csv(self):
        with open(CSV, newline="") as f:
            rows = list(csv.reader(f))
        bad = self.dir / "bad.csv"
        with open(bad, "w", newline="") as f:
            csv.writer(f).writerows(rows[:-1])  # drop one task row
        out = self.dir / "bad.json"
        r = run("--csv", str(bad), "--out", str(out))
        self.assertEqual(r.returncode, 1)
        self.assertIn("error", r.stderr)
        self.assertFalse(out.exists())

    def test_bad_group_counts(self):
        with open(CSV, newline="") as f:
            rows = list(csv.reader(f))
        i = next(i for i, r in enumerate(rows) if r[-1] == "UNTESTED" and r[0] != "httpx_3672")
        j = next(j for j, r in enumerate(rows) if r[-1] == "HARD_31B_FAILS")
        rows[i][-1] = "HARD_31B_FAILS"
        bad = self.dir / "bad2.csv"
        with open(bad, "w", newline="") as f:
            csv.writer(f).writerows(rows)
        out = self.dir / "bad2.json"
        r = run("--csv", str(bad), "--out", str(out))
        self.assertEqual(r.returncode, 1)
        self.assertIn("group", r.stderr)
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
