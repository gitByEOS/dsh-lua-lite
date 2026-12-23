import os

from dsh_lua.host.workspace_files import WorkspaceFiles


def test_grep_reads_a_regular_file(tmp_path):
    (tmp_path / "note.txt").write_text("keep\ncheckpoint\n", encoding="utf-8")
    nested = tmp_path / "pkg"
    nested.mkdir()
    (nested / "other.txt").write_text("checkpoint elsewhere\n", encoding="utf-8")
    root = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        files = WorkspaceFiles(root)
        found = files.execute("grep", {"pattern": "checkpoint", "path": "note.txt"})
        directory = files.execute("grep", {"pattern": "checkpoint", "path": "pkg"})
        missing = files.execute("grep", {"pattern": "checkpoint", "path": "missing.txt"})
    finally:
        os.close(root)
    assert found == {"state": "succeeded", "value": {
        "matches": [{"path": "note.txt", "line": 2, "text": "checkpoint"}], "truncated": False,
    }}
    assert directory["state"] == "succeeded"
    assert directory["value"]["matches"] == [{"path": "pkg/other.txt", "line": 1, "text": "checkpoint elsewhere"}]
    assert missing == {"state": "failed", "code": "file_not_available"}


def test_ac_tl_047(tmp_path):
    docs = tmp_path / "docs" / "designs"
    docs.mkdir(parents=True)
    (tmp_path / "docs" / "task.md").write_text("task\n", encoding="utf-8")
    (docs / "index.md").write_text("index\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("readme\n", encoding="utf-8")
    root = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        files = WorkspaceFiles(root)
        nested = files.execute("glob", {"pattern": "docs/**"})
        from_dot = files.execute("glob", {"pattern": "docs/**", "path": "."})
        from_dot_slash = files.execute("glob", {"pattern": "docs/**", "path": "./"})
        from_slash = files.execute("glob", {"pattern": "*.md", "path": "./docs"})
        omitted = files.execute("glob", {"pattern": "*.md"})
    finally:
        os.close(root)
    expected = ["docs/designs/index.md", "docs/task.md"]
    assert nested == {"state": "succeeded", "value": {"paths": expected, "truncated": False}}
    assert from_dot == nested
    assert from_dot_slash == nested
    assert from_slash == nested
    assert omitted["state"] == "succeeded"
    assert omitted["value"]["paths"] == ["README.md", "docs/designs/index.md", "docs/task.md"]
