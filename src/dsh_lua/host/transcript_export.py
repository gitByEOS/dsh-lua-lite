"""同一 SQLite 水位捕获、限量收集与原子发布会话导出。"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import uuid

from dsh_lua.api import ApplicationError
from dsh_lua.host.asset_store import (
    AssetStore, ensure_directory, identifier, open_private, sync_directory, write_private,
)


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


class _Snapshot:
    def __init__(self, max_bytes):
        self.max_bytes = max_bytes
        self.size_bytes = 0
        self.files = {}
        self.headers = []
        self.assets = []
        self.watermark = 0

    def reserve(self, size_bytes):
        if size_bytes > self.max_bytes - self.size_bytes:
            raise ApplicationError("export_too_large")
        self.size_bytes += size_bytes

    def add(self, path, data):
        self.reserve(len(data))
        self.files[path] = data

    def manifest_files(self):
        return [{"path": path, "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                for path, data in sorted(self.files.items())]


def _stored_json(value):
    try:
        result = json.loads(value)
    except (TypeError, ValueError, RecursionError):
        raise ApplicationError("storage_corrupt") from None
    if not isinstance(result, dict):
        raise ApplicationError("storage_corrupt")
    return result


def _capture(connection, project, project_id, root_session_id, max_bytes):
    snapshot = _Snapshot(max_bytes)
    root = connection.execute("SELECT root_session_id, depth FROM sessions WHERE session_id=?",
                              (root_session_id,)).fetchone()
    if root is None:
        raise ApplicationError("session_not_found")
    if root["depth"] != 0 or root["root_session_id"] != root_session_id:
        raise ApplicationError("subagent_not_resumable")
    snapshot.watermark = connection.execute("SELECT COALESCE(MAX(event_id), 0) FROM events").fetchone()[0]
    header_budget = connection.execute(
        "SELECT COALESCE(SUM(length(CAST(header AS BLOB))), 0) FROM sessions WHERE root_session_id=?",
        (root_session_id,)).fetchone()[0]
    event_budget = connection.execute(
        "SELECT COALESCE(SUM(length(CAST(body AS BLOB))), 0) FROM events WHERE root_session_id=? AND event_id<=?",
        (root_session_id, snapshot.watermark)).fetchone()[0]
    if header_budget + event_budget > max_bytes:
        raise ApplicationError("export_too_large")
    for row in connection.execute("SELECT *, length(CAST(header AS BLOB)) AS bytes FROM sessions "
                                  "WHERE root_session_id=? ORDER BY depth, session_id", (root_session_id,)):
        snapshot.reserve(row["bytes"])
        header = _stored_json(row["header"])
        if header.get("session_id") != row["session_id"] or header.get("root_session_id") != root_session_id:
            raise ApplicationError("storage_corrupt")
        try:
            identifier(header["session_id"])
        except ApplicationError:
            raise ApplicationError("storage_corrupt") from None
        snapshot.headers.append(header)
    references = {}
    chunks = {header["session_id"]: [] for header in snapshot.headers}
    assets = AssetStore(project)
    for row in connection.execute(
            "SELECT *, length(CAST(body AS BLOB)) AS bytes FROM events "
            "WHERE root_session_id=? AND event_id<=? ORDER BY event_id", (root_session_id, snapshot.watermark)):
        snapshot.reserve(row["bytes"])
        event = _stored_json(row["body"])
        if (event.get("session_id") != row["session_id"] or event.get("root_session_id") != root_session_id
                or row["session_id"] not in chunks or "event_id" in event or "seq" in event):
            raise ApplicationError("storage_corrupt")
        event = {**event, "event_id": row["event_id"], "seq": row["seq"]}
        line = _json_bytes(event) + b"\n"
        snapshot.reserve(len(line) - row["bytes"])
        chunks[row["session_id"]].append(line)
        for digest, size_bytes in assets.references(event):
            if digest in references and references[digest] != size_bytes:
                raise ApplicationError("asset_integrity_error", {"digest": digest})
            references[digest] = size_bytes
    for session_id, lines in chunks.items():
        relative = (f"{session_id}.jsonl" if session_id == root_session_id
                    else f"subagents/{session_id}.jsonl")
        snapshot.files[relative] = b"".join(lines)
    for digest, size_bytes in sorted(references.items()):
        snapshot.reserve(size_bytes)
        relative = f"assets/sha256/{digest[:2]}/{digest}"
        snapshot.files[relative] = assets.read(digest, size_bytes)
        snapshot.assets.append({"digest": digest, "size_bytes": size_bytes, "path": relative})
    manifest = {"format": "dsh-lua.transcript.v1", "project_id": project_id,
                "root_session_id": root_session_id, "watermark": snapshot.watermark,
                "sessions": snapshot.headers, "assets": snapshot.assets,
                "files": snapshot.manifest_files()}
    # header 已计入预算，manifest 只增加剩余结构与摘要开销。
    header_bytes = sum(len(_json_bytes(header)) for header in snapshot.headers)
    manifest_bytes = _json_bytes(manifest)
    snapshot.reserve(len(manifest_bytes) - header_bytes)
    snapshot.files["manifest.json"] = manifest_bytes
    return snapshot


def _verify_written(path, expected):
    descriptor = open_private(path, os.O_RDONLY)
    with os.fdopen(descriptor, "rb") as stream:
        if os.fstat(stream.fileno()).st_size != len(expected):
            raise ApplicationError("storage_error")
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != hashlib.sha256(expected).hexdigest():
        raise ApplicationError("storage_error")


def _publish(project, project_id, root_session_id, snapshot):
    export_id = uuid.uuid4().hex
    staging_root = ensure_directory(project / ".staging")
    staging = ensure_directory(staging_root / ("export-" + export_id))
    transcripts = ensure_directory(project / "agent-transcripts")
    target_root = ensure_directory(transcripts / root_session_id)
    target = target_root / export_id
    is_published = False
    try:
        for relative, data in sorted(snapshot.files.items()):
            path = staging / relative
            current = staging
            for name in Path(relative).parts[:-1]:
                current = ensure_directory(current / name)
            write_private(path, data)
            _verify_written(path, data)
        directories = [path for path in staging.rglob("*") if path.is_dir()]
        for directory in sorted(directories, key=lambda path: len(path.parts), reverse=True):
            sync_directory(directory)
        sync_directory(staging)
        os.rename(staging, target)
        is_published = True
        sync_directory(target_root)
        sync_directory(staging_root)
    except OSError:
        if is_published:
            raise ApplicationError("storage_result_unknown", {
                "project_id": project_id, "root_session_id": root_session_id,
                "path": str(target), "watermark": snapshot.watermark,
            }) from None
        raise
    finally:
        if not is_published:
            shutil.rmtree(staging)
    return target


def export_transcript(connection, project, project_id, root_session_id, max_bytes):
    snapshot = _capture(connection, project, project_id, root_session_id, max_bytes)
    connection.execute("ROLLBACK")
    path = _publish(project, project_id, root_session_id, snapshot)
    return {"state": "succeeded", "project_id": project_id, "root_session_id": root_session_id,
            "path": str(path), "watermark": snapshot.watermark}
