"""Per-session cache facade."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator

from magi_plugin_sdk.fs import (
    append_jsonl,
    append_jsonl_many,
    atomic_write_bytes,
)
from .contracts import EditOp, EditRecord, ReadRecord, SnapshotRef
from .errors import SessionCacheCorruptError, SnapshotIntegrityError
from .root import WorkspaceCacheRoot


_HASH_BUF = 1 << 20  # 1 MiB


def _now_ms() -> int:
    return int(time.time() * 1000)


def file_version(info: os.stat_result) -> str:
    """Return an opaque revision identity without disclosing filesystem metadata."""
    signature = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return hashlib.sha256(repr(signature).encode("ascii")).hexdigest()


def _relative_posix(workspace: Path, target: Path) -> str:
    workspace_resolved = workspace.resolve()
    parent = target.parent.resolve()
    candidate = parent / target.name
    try:
        return candidate.relative_to(workspace_resolved).as_posix()
    except ValueError as exc:
        raise ValueError(f"path is outside workspace_root: {target}") from exc


@dataclass
class SessionCache:
    root: WorkspaceCacheRoot
    session_id: str

    @property
    def session_dir(self) -> Path:
        d = self.root.session_dir_for(self.session_id)
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def reads_log(self) -> Path:
        return self.session_dir / "read-ranges.jsonl"

    def record_read(
        self, path: str | Path, *, offset: int, data: bytes, observed: os.stat_result,
    ) -> ReadRecord:
        """Record bytes from the original descriptor, never reread a replacement."""
        target = Path(path)
        rel = _relative_posix(self.root.workspace_root, target)
        current = target.stat()
        if not stat.S_ISREG(observed.st_mode) or file_version(current) != file_version(observed):
            raise ValueError("The inspected file has changed")
        if offset < 0 or offset + len(data) > observed.st_size or (not data and observed.st_size):
            raise ValueError("Invalid observed byte range")
        rec = ReadRecord(
            path=rel,
            version=file_version(observed),
            offset=offset,
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
            line_count=data.count(b"\n"),
            mtime_ms=observed.st_mtime_ns // 1_000_000,
            ts_ms=_now_ms(),
        )
        append_jsonl(self.reads_log, rec.model_dump())
        return rec

    def has_read(self, path: str | Path) -> bool:
        """Recheck only the inspected range, with the same file revision."""
        target = Path(path)
        try:
            rel = _relative_posix(self.root.workspace_root, target)
            version = file_version(target.stat())
        except (FileNotFoundError, ValueError):
            return False
        for rec in self.iter_reads():
            if rec.path != rel or rec.version != version:
                continue
            with target.open("rb") as handle:
                handle.seek(rec.offset)
                digest = hashlib.sha256()
                remaining = rec.size_bytes
                while remaining:
                    block = handle.read(min(_HASH_BUF, remaining))
                    if not block:
                        return False
                    digest.update(block)
                    remaining -= len(block)
                return (
                    digest.hexdigest() == rec.sha256
                    and file_version(os.fstat(handle.fileno())) == version
                )
        return False

    def iter_reads(self) -> Iterator[ReadRecord]:
        log = self.reads_log
        if not log.exists():
            return
        with open(log, "r", encoding="utf-8") as f:
            for line_no, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise SessionCacheCorruptError(
                        f"read-ranges.jsonl line {line_no} is not valid JSON"
                    ) from exc
                yield ReadRecord.model_validate(payload)

    @property
    def edits_log(self) -> Path:
        return self.session_dir / "edits.jsonl"

    def record_edit(
        self,
        *,
        path: str | Path,
        op: EditOp,
        sha256_before: str,
        sha256_after: str,
        snapshot_ref: str,
    ) -> EditRecord:
        target = Path(path)
        rel = _relative_posix(self.root.workspace_root, target)
        rec = EditRecord(
            path=rel,
            op=op,
            sha256_before=sha256_before,
            sha256_after=sha256_after,
            snapshot_ref=snapshot_ref,
            ts_ms=_now_ms(),
        )
        self.record_edits((rec,))
        return rec

    def record_edits(
        self,
        records: Iterable[EditRecord],
    ) -> tuple[EditRecord, ...]:
        """Append a complete edit group without leaving a partial group."""
        prepared = tuple(records)
        for record in prepared:
            raw_path = Path(record.path)
            if raw_path.is_absolute():
                raise ValueError(f"edit record path must be relative: {record.path}")
            normalized = _relative_posix(
                self.root.workspace_root,
                self.root.workspace_root / raw_path,
            )
            if normalized != raw_path.as_posix():
                raise ValueError(f"edit record path is invalid: {record.path}")
        append_jsonl_many(
            self.edits_log,
            (record.model_dump() for record in prepared),
        )
        return prepared

    def iter_edits(self) -> Iterator[EditRecord]:
        log = self.edits_log
        if not log.exists():
            return
        with open(log, "r", encoding="utf-8") as f:
            for line_no, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise SessionCacheCorruptError(
                        f"edits.jsonl line {line_no} is not valid JSON"
                    ) from exc
                yield EditRecord.model_validate(payload)

    @property
    def snapshots_dir(self) -> Path:
        d = self.session_dir / "snapshots"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _snapshot_path(self, sha: str) -> Path:
        return self.snapshots_dir / f"{sha}.bin"

    def write_snapshot(self, data: bytes) -> SnapshotRef:
        sha = hashlib.sha256(data).hexdigest()
        path = self._snapshot_path(sha)
        if not path.exists():
            atomic_write_bytes(path, data)
        return SnapshotRef(sha256=sha)

    def read_snapshot(self, ref: SnapshotRef) -> bytes:
        path = self._snapshot_path(ref.sha256)
        if not path.exists():
            raise FileNotFoundError(path)
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != ref.sha256:
            raise SnapshotIntegrityError(
                f"snapshot {ref.sha256} bytes do not match expected hash"
            )
        return data
