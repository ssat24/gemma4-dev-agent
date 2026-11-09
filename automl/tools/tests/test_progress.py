import csv, pathlib, subprocess, sys

TOOLS = pathlib.Path(__file__).resolve().parents[1]
HEAD = "version\tcommit\tdev_pass\tcheck_pass\tmean_min\ttop_tag\tkaggle\tstatus\tlever\tdescription\n"


def run(tmp_path, rows):
    res = tmp_path / "r.tsv"
    res.write_text(HEAD + rows)
    g = tmp_path / "G.md"
    g.write_text("a\n<!-- PROGRESS:BEGIN (auto-written by tools/progress.py; do not edit) -->\nold\n<!-- PROGRESS:END -->\nb\n")
    out = subprocess.run([sys.executable, "-I", str(TOOLS / "progress.py"), "--results", str(res), "--guide", str(g)],
                         capture_output=True, text=True)
    return out, g.read_text()


def test_up_down_and_idempotent(tmp_path):
    rows = ("v000\ta\t7/24\t-\t1.8\twrong_fix\t-\tkeep\t-\tbase\n"
            "v001\tb\t10/24\t-\t1.7\twrong_fix\t-\tkeep\tL1\tup\n"
            "v002\tc\t8/24\t-\t1.9\twrong_fix\t-\tdiscard\tL2\tdown\n"
            "v003\td\t0/0\t-\t0.0\t-\t-\tcrash\tL4\tbad\n")
    out, g = run(tmp_path, rows)
    assert out.returncode == 0, out.stderr
    assert "UP   +3" in g and "DOWN -2" in g and "(crash)" in g
    assert "best so far: v001 (10/24 on dev)" in g
    assert g.startswith("a\n") and g.endswith("b\n")
    out2, g2 = run(tmp_path, rows)
    assert g2 == g


def test_empty(tmp_path):
    out, g = run(tmp_path, "")
    assert out.returncode == 0 and "no experiments logged yet" in g
