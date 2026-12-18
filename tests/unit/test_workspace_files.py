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
