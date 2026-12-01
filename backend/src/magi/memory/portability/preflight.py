"""Inspect restore sources and retain immutable private candidates until confirmation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import uuid

from pydantic import ValidationError

from ...utils.file_io import atomic_write_text
from ...utils.runtime import RuntimePaths
from .backup import _fsync_file, _require_free_space
from .crypto import ENCRYPTED_BACKUP_MAGIC, decrypt_backup_payload, is_encrypted_backup
from .errors import BackupPasswordRequiredError, MemoryPortabilityError
from .fs_helpers import ensure_private_directory, open_private_exclusive
from .models import (
    MAX_BACKUP_CONTAINER_BYTES,
    MAX_BACKUP_MANIFEST_BYTES,
    BackupFileRecord,
    BackupInspection,
    BackupManifest,
    RestoreCandidateMetadata,
    utc_now_iso,
)
from .staged_databases import prepare_staged_databases
from .storage import sha256_file, snapshot_file_record_count
from .vault_payload import extract_vault_payload

RESTORE_CANDIDATE_TTL = timedelta(minutes=30)


def backup_requires_password(source_path: Path) -> bool:
    """Probe only the authenticated-envelope magic without retaining source data."""

    descriptor, _details = _open_external_regular_file(source_path)
    try:
        return os.read(descriptor, len(ENCRYPTED_BACKUP_MAGIC)) == ENCRYPTED_BACKUP_MAGIC
    finally:
        os.close(descriptor)


def inspect_memory_backup(
    *,
    source_path: Path,
    password: str | None,
    runtime_paths: RuntimePaths,
    archive_target: Path,
) -> BackupInspection:
    """Validate, migrate, and retain an immutable private restore candidate."""

    cleanup_expired_candidates(runtime_paths)
    if backup_requires_password(source_path) and password is None:
        raise BackupPasswordRequiredError()

    candidate_id = str(uuid.uuid4())
    candidates_root = runtime_paths.memory_portability_dir / "candidates"
    ensure_private_directory(candidates_root)
    candidate_root = candidates_root / candidate_id
    candidate_root.mkdir(mode=0o700, exist_ok=False)
    if os.name != "nt":
        candidate_root.chmod(0o700)
    source_copy = candidate_root / "source.magibackup"
    payload_zip = candidate_root / "payload.zip"
    extracted_root = candidate_root / "payload"
    try:
        _copy_external_backup(source_path, source_copy)
        encrypted = is_encrypted_backup(source_copy)
        if encrypted:
            if password is None:
                raise BackupPasswordRequiredError()
            decrypt_backup_payload(source_copy, payload_zip, password)
        else:
            if password is not None:
                raise MemoryPortabilityError(
                    "password_not_allowed",
                    "The selected backup is not encrypted.",
                )
            _copy_private_file(source_copy, payload_zip, max_bytes=MAX_BACKUP_CONTAINER_BYTES)

        manifest = extract_vault_payload(
            payload_zip=payload_zip,
            extracted_root=extracted_root,
            encrypted=encrypted,
        )
        compatibility = prepare_staged_databases(extracted_root, manifest)
        staged_files = _build_staged_inventory(extracted_root, manifest)
        inspected_at = utc_now_iso()
        expires_at = datetime.now(timezone.utc) + RESTORE_CANDIDATE_TTL
        expires_at_text = expires_at.isoformat(timespec="seconds").replace("+00:00", "Z")
        resolved_archive_target = _validate_archive_target(archive_target)
        source_copy.unlink(missing_ok=True)
        payload_zip.unlink(missing_ok=True)

        metadata_payload = {
            "format": "magi-memory-restore-candidate",
            "format_version": 1,
            "candidate_id": candidate_id,
            "fingerprint": "0" * 64,
            "inspected_at": inspected_at,
            "expires_at": expires_at_text,
            "archive_target": str(resolved_archive_target),
            "compatibility": compatibility,
            "manifest": manifest.model_dump(mode="json"),
            "staged_files": [record.model_dump(mode="json") for record in staged_files],
        }
        metadata_payload["fingerprint"] = _candidate_fingerprint(metadata_payload)
        metadata = RestoreCandidateMetadata.model_validate(metadata_payload)
        metadata_path = candidate_root / "candidate.json"
        atomic_write_text(
            metadata_path,
            json.dumps(
                metadata.model_dump(mode="json"),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
        if os.name != "nt":
            metadata_path.chmod(0o600)
        _fsync_file(metadata_path)

        warnings = [
            "restore_replaces_current_memory",
            "deleted_memories_may_return",
            *manifest.limitations,
        ]
        return BackupInspection(
            candidate_id=candidate_id,
            fingerprint=metadata.fingerprint,
            created_at=manifest.created_at,
            magi_version=manifest.magi_version,
            encrypted=manifest.encrypted,
            compatibility=compatibility,
            scope=list(manifest.scope),
            counts=dict(manifest.counts),
            warnings=warnings,
            expires_at=expires_at_text,
        )
    except BaseException as exc:
        shutil.rmtree(candidate_root, ignore_errors=True)
        if isinstance(exc, (KeyboardInterrupt, MemoryPortabilityError, SystemExit)):
            raise
        raise MemoryPortabilityError(
            "backup_inspection_failed",
            "The selected backup could not be inspected safely.",
        ) from exc


def load_restore_candidate(
    *,
    runtime_paths: RuntimePaths,
    candidate_id: str,
    fingerprint: str | None = None,
) -> tuple[Path, dict[str, object], BackupManifest]:
    """Load one unexpired candidate and reverify every staged file."""

    parsed_id = _parse_candidate_id(candidate_id)
    candidate_root = runtime_paths.memory_portability_dir / "candidates" / str(parsed_id)
    try:
        details = candidate_root.lstat()
    except OSError as exc:
        raise MemoryPortabilityError(
            "candidate_unavailable",
            "The inspected restore candidate is no longer available.",
            status_code=404,
        ) from exc
    if (
        stat.S_ISLNK(details.st_mode)
        or not stat.S_ISDIR(details.st_mode)
        or not _has_private_permissions(details)
    ):
        raise MemoryPortabilityError(
            "candidate_unavailable",
            "The inspected restore candidate is no longer available.",
            status_code=404,
        )

    try:
        raw_metadata = _read_regular_file(
            candidate_root / "candidate.json",
            max_bytes=MAX_BACKUP_MANIFEST_BYTES,
        )
        metadata = RestoreCandidateMetadata.model_validate_json(raw_metadata)
    except (OSError, ValidationError, ValueError) as exc:
        shutil.rmtree(candidate_root, ignore_errors=True)
        raise MemoryPortabilityError(
            "candidate_unavailable",
            "The inspected restore candidate is no longer available.",
            status_code=404,
        ) from exc
    try:
        if metadata.candidate_id != candidate_id:
            raise MemoryPortabilityError(
                "candidate_changed",
                "The restore candidate metadata changed after inspection.",
            )
        if fingerprint is not None and metadata.fingerprint != fingerprint:
            raise MemoryPortabilityError(
                "candidate_changed",
                "The restore candidate fingerprint does not match.",
            )
        if _candidate_fingerprint(metadata.model_dump(mode="json")) != metadata.fingerprint:
            raise MemoryPortabilityError(
                "candidate_changed",
                "The restore candidate metadata changed after inspection.",
            )
        expires_at = _parse_utc_timestamp(metadata.expires_at, label="candidate expiry")
        if expires_at <= datetime.now(timezone.utc):
            raise MemoryPortabilityError(
                "candidate_expired",
                "The inspected restore candidate has expired.",
            )
        _verify_staged_inventory(candidate_root / "payload", metadata.staged_files)
    except MemoryPortabilityError:
        shutil.rmtree(candidate_root, ignore_errors=True)
        raise
    return candidate_root, metadata.model_dump(mode="json"), metadata.manifest


def delete_restore_candidate(*, runtime_paths: RuntimePaths, candidate_id: str) -> None:
    """Delete one private inspected candidate by its generated UUID."""

    try:
        parsed_id = _parse_candidate_id(candidate_id)
    except MemoryPortabilityError:
        return
    shutil.rmtree(
        runtime_paths.memory_portability_dir / "candidates" / str(parsed_id),
        ignore_errors=True,
    )


def cleanup_expired_candidates(runtime_paths: RuntimePaths) -> int:
    """Remove only UUID-named candidate directories that are expired or invalid."""

    candidates_root = runtime_paths.memory_portability_dir / "candidates"
    try:
        root_details = candidates_root.lstat()
    except FileNotFoundError:
        return 0
    except OSError:
        return 0
    if stat.S_ISLNK(root_details.st_mode) or not stat.S_ISDIR(root_details.st_mode):
        return 0
    removed = 0
    for entry in candidates_root.iterdir():
        try:
            parsed_id = uuid.UUID(entry.name)
            details = entry.lstat()
        except (ValueError, OSError):
            continue
        if parsed_id.version != 4 or str(parsed_id) != entry.name:
            continue
        if stat.S_ISLNK(details.st_mode):
            entry.unlink(missing_ok=True)
            removed += 1
            continue
        if not stat.S_ISDIR(details.st_mode):
            continue
        try:
            raw = _read_regular_file(entry / "candidate.json", max_bytes=MAX_BACKUP_MANIFEST_BYTES)
            metadata = RestoreCandidateMetadata.model_validate_json(raw)
            expires_at = _parse_utc_timestamp(metadata.expires_at, label="candidate expiry")
        except (OSError, ValidationError, ValueError, MemoryPortabilityError):
            expires_at = datetime.min.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            shutil.rmtree(entry, ignore_errors=True)
            removed += 1
    return removed


def _build_staged_inventory(
    extracted_root: Path,
    manifest: BackupManifest,
) -> list[BackupFileRecord]:
    records: list[BackupFileRecord] = []
    for source_record in sorted(manifest.files, key=lambda item: item.path):
        path = extracted_root.joinpath(*PurePosixPath(source_record.path).parts)
        try:
            details = path.lstat()
        except OSError as exc:
            raise MemoryPortabilityError(
                "candidate_invalid",
                "A staged restore file is unavailable.",
            ) from exc
        if (
            stat.S_ISLNK(details.st_mode)
            or not stat.S_ISREG(details.st_mode)
            or details.st_nlink != 1
            or not _has_private_permissions(details)
        ):
            raise MemoryPortabilityError(
                "candidate_invalid",
                "A staged restore file is not a private regular file.",
            )
        records.append(
            BackupFileRecord(
                path=source_record.path,
                purpose=source_record.purpose,
                size_bytes=details.st_size,
                record_count=snapshot_file_record_count(
                    path,
                    source_record.purpose,
                ),
                sha256=sha256_file(path),
            )
        )
    return records


def _verify_staged_inventory(
    extracted_root: Path,
    records: list[BackupFileRecord],
) -> None:
    try:
        _verify_staged_inventory_unchecked(extracted_root, records)
    except MemoryPortabilityError:
        raise
    except OSError as exc:
        raise MemoryPortabilityError(
            "candidate_changed",
            "The restore candidate files changed after inspection.",
        ) from exc


def _verify_staged_inventory_unchecked(
    extracted_root: Path,
    records: list[BackupFileRecord],
) -> None:
    try:
        root_details = extracted_root.lstat()
    except OSError as exc:
        raise MemoryPortabilityError(
            "candidate_changed",
            "The restore candidate files changed after inspection.",
        ) from exc
    if (
        stat.S_ISLNK(root_details.st_mode)
        or not stat.S_ISDIR(root_details.st_mode)
        or not _has_private_permissions(root_details)
    ):
        raise MemoryPortabilityError(
            "candidate_changed",
            "The restore candidate files changed after inspection.",
        )
    expected = {record.path: record for record in records}
    expected_directories = {
        parent.as_posix()
        for archive_path in expected
        for parent in PurePosixPath(archive_path).parents
        if parent.as_posix() != "."
    }
    actual: set[str] = set()
    actual_directories: set[str] = set()
    for directory, directory_names, file_names in os.walk(extracted_root, followlinks=False):
        directory_path = Path(directory)
        for name in directory_names:
            child = directory_path / name
            details = child.lstat()
            if (
                stat.S_ISLNK(details.st_mode)
                or not stat.S_ISDIR(details.st_mode)
                or not _has_private_permissions(details)
            ):
                raise MemoryPortabilityError(
                    "candidate_changed",
                    "The restore candidate files changed after inspection.",
                )
            actual_directories.add(child.relative_to(extracted_root).as_posix())
        for name in file_names:
            path = directory_path / name
            details = path.lstat()
            if (
                stat.S_ISLNK(details.st_mode)
                or not stat.S_ISREG(details.st_mode)
                or not _has_private_permissions(details)
            ):
                raise MemoryPortabilityError(
                    "candidate_changed",
                    "The restore candidate files changed after inspection.",
                )
            actual.add(path.relative_to(extracted_root).as_posix())
    if actual != set(expected) or actual_directories != expected_directories:
        raise MemoryPortabilityError(
            "candidate_changed",
            "The restore candidate file inventory changed after inspection.",
        )
    for archive_path, record in expected.items():
        path = extracted_root.joinpath(*PurePosixPath(archive_path).parts)
        details = path.lstat()
        if (
            details.st_nlink != 1
            or details.st_size != record.size_bytes
            or _verified_sha256(path, details) != record.sha256
        ):
            raise MemoryPortabilityError(
                "candidate_changed",
                "A restore candidate file changed after inspection.",
            )


def _candidate_fingerprint(metadata: dict[str, object]) -> str:
    canonical = dict(metadata)
    canonical.pop("fingerprint", None)
    encoded = json.dumps(
        canonical,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _copy_external_backup(source_path: Path, destination: Path) -> str:
    descriptor, before = _open_external_regular_file(source_path)
    _require_free_space(
        destination.parent,
        before.st_size * 3 + max(before.st_size // 5, 8 * 1024 * 1024),
    )
    digest = hashlib.sha256()
    copied = 0
    try:
        with (
            os.fdopen(descriptor, "rb") as input_handle,
            open_private_exclusive(destination) as output_handle,
        ):
            while chunk := input_handle.read(1024 * 1024):
                copied += len(chunk)
                if copied > MAX_BACKUP_CONTAINER_BYTES:
                    raise MemoryPortabilityError(
                        "backup_too_large",
                        "The selected backup exceeds the supported size.",
                    )
                digest.update(chunk)
                output_handle.write(chunk)
            output_handle.flush()
            os.fsync(output_handle.fileno())
            after = os.fstat(input_handle.fileno())
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    if (
        copied != before.st_size
        or after.st_dev != before.st_dev
        or after.st_ino != before.st_ino
        or after.st_size != before.st_size
        or after.st_mtime_ns != before.st_mtime_ns
    ):
        destination.unlink(missing_ok=True)
        raise MemoryPortabilityError(
            "backup_changed",
            "The selected backup changed while it was being inspected.",
        )
    return digest.hexdigest()


def _copy_private_file(source: Path, destination: Path, *, max_bytes: int) -> None:
    copied = 0
    with source.open("rb") as input_handle, open_private_exclusive(destination) as output_handle:
        while chunk := input_handle.read(1024 * 1024):
            copied += len(chunk)
            if copied > max_bytes:
                raise MemoryPortabilityError(
                    "backup_too_large",
                    "The selected backup exceeds the supported size.",
                )
            output_handle.write(chunk)
        output_handle.flush()
        os.fsync(output_handle.fileno())


def _open_external_regular_file(path: Path) -> tuple[int, os.stat_result]:
    expanded = Path(path).expanduser()
    try:
        details = expanded.lstat()
        if not stat.S_ISREG(details.st_mode) or details.st_nlink != 1:
            raise OSError("not a singly linked regular file")
        if details.st_size <= 0 or details.st_size > MAX_BACKUP_CONTAINER_BYTES:
            raise MemoryPortabilityError(
                "backup_too_large",
                "The selected backup is empty or exceeds the supported size.",
            )
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
        descriptor = os.open(expanded, flags)
        opened = os.fstat(descriptor)
        if (
            opened.st_dev != details.st_dev
            or opened.st_ino != details.st_ino
            or not stat.S_ISREG(opened.st_mode)
            or opened.st_nlink != 1
        ):
            os.close(descriptor)
            raise OSError("file identity changed")
        return descriptor, opened
    except MemoryPortabilityError:
        raise
    except OSError as exc:
        raise MemoryPortabilityError(
            "backup_unreadable",
            "The selected backup is not a readable regular file.",
        ) from exc


def _read_regular_file(path: Path, *, max_bytes: int) -> bytes:
    details = path.lstat()
    if (
        stat.S_ISLNK(details.st_mode)
        or not stat.S_ISREG(details.st_mode)
        or details.st_nlink != 1
        or details.st_size > max_bytes
        or not _has_private_permissions(details)
    ):
        raise OSError("not a bounded regular file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    descriptor = os.open(path, flags)
    try:
        opened = os.fstat(descriptor)
        if opened.st_dev != details.st_dev or opened.st_ino != details.st_ino:
            raise OSError("file identity changed")
        chunks: list[bytes] = []
        total = 0
        while chunk := os.read(descriptor, min(1024 * 1024, max_bytes + 1 - total)):
            total += len(chunk)
            if total > max_bytes:
                raise OSError("file exceeds bound")
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(descriptor)


def _verified_sha256(path: Path, expected: os.stat_result) -> str:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    descriptor = os.open(path, flags)
    digest = hashlib.sha256()
    try:
        before = os.fstat(descriptor)
        if (
            before.st_dev != expected.st_dev
            or before.st_ino != expected.st_ino
            or before.st_size != expected.st_size
            or before.st_nlink != 1
            or not stat.S_ISREG(before.st_mode)
            or not _has_private_permissions(before)
        ):
            raise OSError("file identity changed")
        while chunk := os.read(descriptor, 1024 * 1024):
            digest.update(chunk)
        after = os.fstat(descriptor)
        if (
            after.st_dev != before.st_dev
            or after.st_ino != before.st_ino
            or after.st_size != before.st_size
            or after.st_mtime_ns != before.st_mtime_ns
        ):
            raise OSError("file changed while hashing")
    finally:
        os.close(descriptor)
    return digest.hexdigest()


def _has_private_permissions(details: os.stat_result) -> bool:
    return os.name == "nt" or stat.S_IMODE(details.st_mode) & 0o077 == 0


def _validate_archive_target(path: Path) -> Path:
    expanded = Path(path).expanduser()
    try:
        unresolved = expanded.lstat()
        if stat.S_ISLNK(unresolved.st_mode) or not stat.S_ISDIR(unresolved.st_mode):
            raise OSError("not a regular directory")
        resolved = expanded.resolve(strict=True)
        details = resolved.lstat()
    except OSError as exc:
        raise MemoryPortabilityError(
            "archive_target_invalid",
            "The configured memory archive directory is unavailable.",
            status_code=500,
        ) from exc
    if stat.S_ISLNK(details.st_mode) or not stat.S_ISDIR(details.st_mode):
        raise MemoryPortabilityError(
            "archive_target_invalid",
            "The configured memory archive path is not a regular directory.",
            status_code=500,
        )
    return resolved


def _parse_candidate_id(candidate_id: str) -> uuid.UUID:
    try:
        parsed_id = uuid.UUID(str(candidate_id))
    except ValueError as exc:
        raise MemoryPortabilityError(
            "candidate_invalid",
            "The restore candidate identifier is invalid.",
        ) from exc
    if parsed_id.version != 4 or str(parsed_id) != str(candidate_id):
        raise MemoryPortabilityError(
            "candidate_invalid",
            "The restore candidate identifier is invalid.",
        )
    return parsed_id


def _parse_utc_timestamp(value: object, *, label: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError(f"Invalid {label}")
    parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    if parsed.tzinfo != timezone.utc:
        raise ValueError(f"Invalid {label}")
    return parsed


__all__ = [
    "backup_requires_password",
    "cleanup_expired_candidates",
    "delete_restore_candidate",
    "inspect_memory_backup",
    "load_restore_candidate",
]
