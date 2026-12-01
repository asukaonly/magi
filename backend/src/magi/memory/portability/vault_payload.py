"""Verify the vault manifest and extract its declared payload into private staging."""

from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import zipfile

from pydantic import ValidationError

from ..manual_entries.asset_types import MAX_UPLOAD_BYTES
from .backup import _require_free_space
from .errors import MemoryPortabilityError
from .fs_helpers import ensure_private_directory
from .models import (
    BACKUP_FORMAT,
    BACKUP_FORMAT_VERSION,
    MAX_BACKUP_MANIFEST_BYTES,
    MAX_BACKUP_UNCOMPRESSED_BYTES,
    BackupManifest,
)
from .zip_container import extract_vault_member, open_vault_zip

RESTORE_MIGRATION_MARGIN_BYTES = 32 * 1024 * 1024
_MAX_CHAT_ATTACHMENT_BYTES = 50 * 1024 * 1024
_MAX_USER_AVATAR_BYTES = 20 * 1024 * 1024


def extract_vault_payload(
    *,
    payload_zip: Path,
    extracted_root: Path,
    encrypted: bool,
) -> BackupManifest:
    """Extract and verify the manifest-bound files before any database is opened."""
    with open_vault_zip(payload_zip) as (archive, info_by_name):
        manifest = _read_vault_manifest(archive, info_by_name, encrypted=encrypted)
        records = {record.path: record for record in manifest.files}
        member_names = set(info_by_name) - {"manifest.json"}
        if member_names != set(records):
            raise MemoryPortabilityError(
                "backup_members_invalid",
                "The backup files do not match its manifest.",
            )
        total_bytes = sum(
            info.file_size for name, info in info_by_name.items() if name != "manifest.json"
        )
        if total_bytes > MAX_BACKUP_UNCOMPRESSED_BYTES:
            raise MemoryPortabilityError(
                "backup_too_large",
                "The backup expands beyond the supported size.",
            )
        largest_memory_database = max(
            record.size_bytes for record in manifest.files if record.purpose in {"l1", "memory"}
        )
        migration_margin = max(
            total_bytes // 5,
            RESTORE_MIGRATION_MARGIN_BYTES,
        )
        _require_free_space(
            extracted_root.parent,
            total_bytes + largest_memory_database + migration_margin,
        )
        extracted_root.mkdir(mode=0o700, exist_ok=False)
        if os.name != "nt":
            extracted_root.chmod(0o700)
        for archive_path in sorted(records):
            info = info_by_name[archive_path]
            record = records[archive_path]
            if info.file_size != record.size_bytes:
                raise MemoryPortabilityError(
                    "backup_size_invalid",
                    "A backup file size does not match its manifest.",
                )
            if record.purpose == "manual_entry_asset" and info.file_size > MAX_UPLOAD_BYTES:
                raise MemoryPortabilityError(
                    "backup_asset_too_large",
                    "A managed memory asset in the backup is too large.",
                )
            if record.purpose == "chat_attachment" and info.file_size > _MAX_CHAT_ATTACHMENT_BYTES:
                raise MemoryPortabilityError(
                    "backup_asset_too_large",
                    "A chat attachment in the backup is too large.",
                )
            if record.purpose == "user_avatar" and info.file_size > _MAX_USER_AVATAR_BYTES:
                raise MemoryPortabilityError(
                    "backup_asset_too_large",
                    "A user avatar in the backup is too large.",
                )
            destination = extracted_root.joinpath(*PurePosixPath(archive_path).parts)
            ensure_private_directory(destination.parent)
            actual_digest = extract_vault_member(archive, info, destination, record.size_bytes)
            if actual_digest != record.sha256:
                raise MemoryPortabilityError(
                    "backup_checksum_invalid",
                    "A backup file failed its integrity check.",
                )
        return manifest


def _read_vault_manifest(
    archive: zipfile.ZipFile, info_by_name: dict[str, zipfile.ZipInfo], *, encrypted: bool
) -> BackupManifest:
    manifest_info = info_by_name.get("manifest.json")
    if manifest_info is None or manifest_info.file_size > MAX_BACKUP_MANIFEST_BYTES:
        raise MemoryPortabilityError(
            "manifest_invalid",
            "The backup manifest is missing or too large.",
        )
    try:
        manifest_payload = json.loads(archive.read(manifest_info).decode("utf-8"))
    except (UnicodeDecodeError, ValueError, zipfile.BadZipFile) as exc:
        raise MemoryPortabilityError(
            "manifest_invalid",
            "The backup manifest is not valid UTF-8 JSON.",
        ) from exc
    if not isinstance(manifest_payload, dict):
        raise MemoryPortabilityError(
            "manifest_invalid",
            "The backup manifest is not a JSON object.",
        )
    if manifest_payload.get("format") != BACKUP_FORMAT:
        raise MemoryPortabilityError(
            "backup_format_invalid",
            "The selected file is not a Magi memory backup.",
        )
    if manifest_payload.get("format_version") != BACKUP_FORMAT_VERSION:
        raise MemoryPortabilityError(
            "backup_version_unsupported",
            "The backup format version is not supported by this Magi version.",
        )
    revisions = manifest_payload.get("schema_revisions")
    if not isinstance(revisions, dict) or any(
        not isinstance(value, str) or not value.strip() for value in revisions.values()
    ):
        raise MemoryPortabilityError(
            "schema_revision_unsupported",
            "The backup was created by an incompatible memory schema.",
        )
    try:
        manifest: BackupManifest = BackupManifest.model_validate(manifest_payload)
    except ValidationError as exc:
        raise MemoryPortabilityError(
            "manifest_invalid",
            "The backup manifest does not satisfy the version-1 contract.",
        ) from exc
    if manifest.encrypted is not encrypted:
        raise MemoryPortabilityError(
            "encryption_state_invalid",
            "The backup encryption envelope does not match its manifest.",
        )
    return manifest
