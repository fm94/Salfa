"""Unified diff parsing + hunk revert."""

from __future__ import annotations

from salfa.diffutil import (
    make_added_file_hunks,
    parse_unified_diff,
    public_file,
    reverse_apply_hunk,
    unified_diff_text,
)

SAMPLE = """diff --git a/app.py b/app.py
index 1111111..2222222 100644
--- a/app.py
+++ b/app.py
@@ -1,4 +1,4 @@
 def add(a, b):
-    return a + b
+    return a + b + 0
 
 
@@ -10,3 +10,4 @@ def sub(a, b):
 def sub(a, b):
-    return a - b
+    return a - b
+    # note
"""


def test_parse_sample_two_hunks():
    files = parse_unified_diff(SAMPLE)
    assert len(files) == 1
    f = files[0]
    assert f["path"] == "app.py" and f["status"] == "M" and len(f["hunks"]) == 2
    h1 = f["hunks"][0]
    assert (h1["old_start"], h1["old_count"], h1["new_start"], h1["new_count"]) == (1, 4, 1, 4)
    pub = public_file(f)
    assert pub["adds"] == 3 and pub["dels"] == 2


def test_new_and_deleted_file_status():
    text = """diff --git a/new.txt b/new.txt
new file mode 100644
index 0000000..e69de29
--- /dev/null
+++ b/new.txt
@@ -0,0 +1,2 @@
+one
+two
diff --git a/old.txt b/old.txt
deleted file mode 100644
index e69de29..0000000
--- a/old.txt
+++ /dev/null
@@ -1,2 +0,0 @@
-one
-two
"""
    files = parse_unified_diff(text)
    assert files[0]["status"] == "A" and files[0]["path"] == "new.txt"
    assert files[1]["status"] == "D" and files[1]["path"] == "old.txt"
    assert files[1]["hunks"][0]["new_count"] == 0


def test_hunk_hash_is_line_number_independent():
    a = SAMPLE
    b = SAMPLE.replace("@@ -10,3 +10,4 @@", "@@ -50,3 +51,4 @@")
    fa, fb = parse_unified_diff(a)[0]["hunks"], parse_unified_diff(b)[0]["hunks"]
    assert fa[1]["hash"] == fb[1]["hash"]
    assert fa[0]["hash"] != fa[1]["hash"]


def test_reverse_apply_hunk_restores_original():
    files = parse_unified_diff(SAMPLE)[0]["hunks"]
    content = "def add(a, b):\n    return a + b + 0\n\n\ndef sub(a, b):\n    return a - b\n    # note\n"
    new_content, err = reverse_apply_hunk(content, files[1])
    assert err is None
    assert "# note" not in new_content
    new_content, err = reverse_apply_hunk(new_content, files[0])
    assert err is None
    assert "return a + b + 0" not in new_content and "return a + b\n" in new_content


def test_reverse_apply_tolerates_shifted_lines():
    hunk = parse_unified_diff(SAMPLE)[0]["hunks"][1]
    # prepend 5 unrelated lines: the hunk's recorded new_start (10) is now wrong
    content = "".join(f"x{i}\n" for i in range(5)) + "def sub(a, b):\n    return a - b\n    # note\n"
    new_content, err = reverse_apply_hunk(content, hunk)
    assert err is None and "# note" not in new_content and "def sub(a, b):" in new_content


def test_reverse_apply_fails_when_content_changed():
    hunk = parse_unified_diff(SAMPLE)[0]["hunks"][1]
    _, err = reverse_apply_hunk("totally different\n", hunk)
    assert err and "no longer applies" in err


def test_reverse_added_file_hunk_removes_lines():
    hunks = make_added_file_hunks("new.txt", "one\ntwo\n")
    content = "one\ntwo\n"
    new_content, err = reverse_apply_hunk(content, hunks[0])
    assert err is None and new_content == ""
    _, err = reverse_apply_hunk("something else\n", hunks[0])
    assert err


def test_unified_diff_text_roundtrip():
    old = "a\nb\nc\n"
    new = "a\nB\nc\nd\n"
    text = unified_diff_text(old, new, "f.txt")
    files = parse_unified_diff(text)
    assert len(files) == 1 and files[0]["path"] == "f.txt"
    hunks = files[0]["hunks"]
    content, err = reverse_apply_hunk(new, hunks[0])
    assert err is None and content == old
