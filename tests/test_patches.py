from gemma_agent.patches import is_test_path, parse_patch


def test_parse_patch_plain_headers():
    p = parse_patch("--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,3 @@ def foo():\n a\n+b\n c\n--- a/y.py\n+++ b/y.py\n@@ -5 +5 @@\n-q\n+r\n")
    assert [f["path"] for f in p["files"]] == ["x.py", "y.py"]
    assert p["files"][0]["symbols"] == ["foo"]
    assert p["files"][1]["added"] == 1
    assert not p["unterminated"] and p["malformed"] == 0


def test_parse_patch_new_file_with_git_header():
    p = parse_patch("diff --git a/n.py b/n.py\nnew file mode 100644\n--- /dev/null\n+++ b/n.py\n@@ -0,0 +1,2 @@\n+class Bar:\n+    pass\n")
    assert p["files"][0]["status"] == "added"
    assert p["files"][0]["symbols"] == ["Bar"]


def test_is_test_path():
    assert is_test_path("tests/test_x.py")
    assert is_test_path("pkg/foo_test.py")
    assert is_test_path("conftest.py")
    assert not is_test_path("scripts/prepare_release.py")
