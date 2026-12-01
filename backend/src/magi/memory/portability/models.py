"""Portable on-disk and API-neutral memory data contracts."""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any, Final, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

BACKUP_FORMAT: Final = "magi-memory-backup"
BACKUP_FORMAT_VERSION = 2
EXPORT_FORMAT = "magi-memory-export"
EXPORT_FORMAT_VERSION = 1
MAX_BACKUP_FILE_COUNT = 250_000
MAX_BACKUP_MANIFEST_BYTES = 16 * 1024 * 1024
# ZIP64-enabled vault container bounds (further bounded by available free disk space).
MAX_BACKUP_MEMBER_BYTES = 16 * 1024 * 1024 * 1024
MAX_BACKUP_UNCOMPRESSED_BYTES = 64 * 1024 * 1024 * 1024
MAX_BACKUP_CONTAINER_BYTES = MAX_BACKUP_UNCOMPRESSED_BYTES
BACKUP_LIMITATIONS = (
    "device_credentials_and_caches_not_included",
    "source_evidence_may_be_unavailable",
    "raw_history_import_content_redacted",
)
BackupPurpose = Literal[
    "l1",
    "memory",
    "archive",
    "manual_entry_asset",
    "chat",
    "chat_attachment",
    "persona_registry",
    "growth_memory",
    "emotional_state",
    "personal_tasks",
    "user_avatar",
]
VaultDatabaseTarget = Literal[
    "l1", "memory_shared", "chat", "persona_registry", "growth_memory", "emotional", "personal_tasks"
]
# (purpose, archive_path, alembic_target, count_key, primary_table)
VAULT_OPTIONAL_DATABASES: tuple[tuple[str, str, VaultDatabaseTarget, str, str], ...] = (
    ("chat", "databases/chat.db", "chat", "chat_messages", "chat_messages"),
    (
        "persona_registry",
        "databases/persona_registry.db",
        "persona_registry",
        "personas",
        "personas",
    ),
    (
        "growth_memory",
        "databases/growth_memory.db",
        "growth_memory",
        "growth_milestones",
        "milestones",
    ),
    (
        "emotional_state",
        "databases/emotional_state.db",
        "emotional",
        "emotional_states",
        "session_micro_states",
    ),
    (
        "personal_tasks",
        "databases/personal_tasks.db",
        "personal_tasks",
        "personal_tasks",
        "personal_items",
    ),
)
VAULT_OPTIONAL_DATABASE_BY_PURPOSE: dict[str, tuple[str, VaultDatabaseTarget, str, str]] = {
    purpose: (archive_path, alembic_target, count_key, primary_table)
    for purpose, archive_path, alembic_target, count_key, primary_table in VAULT_OPTIONAL_DATABASES
}
VAULT_SCOPE_ITEMS = (
    "l0",
    "l1",
    "l2",
    "l3",
    "l4",
    "archives",
    "manual_entry_assets",
    "chat",
    "chat_attachments",
    "personas",
    "growth_memory",
    "emotional_state",
    "personal_tasks",
    "user_avatars",
)
BACKUP_COUNT_KEYS = frozenset(
    {
        "l0_sessions",
        "l0_attention_items",
        "l1_events",
        "l2_entities",
        "l2_relationships",
        "l2_assertions",
        "l2_episodes",
        "l2_experiences",
        "manual_entries",
        "l3_summaries",
        "l4_procedures",
        "archives",
        "manual_entry_assets",
        "chat_messages",
        "chat_attachments",
        "personas",
        "growth_milestones",
        "emotional_states",
        "personal_tasks",
        "user_avatars",
    }
)


def utc_now_iso() -> str:
    """Return a stable UTC timestamp for manifests and candidate metadata."""

    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class BackupFileRecord(BaseModel):
    """Integrity record for one regular file in a backup payload."""

    model_config = ConfigDict(extra="forbid", strict=True)

    path: str = Field(min_length=1, max_length=1024)
    purpose: BackupPurpose
    size_bytes: int = Field(ge=0, le=MAX_BACKUP_MEMBER_BYTES)
    record_count: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class BackupManifest(BaseModel):
    """Self-describing manifest stored inside every ``.magibackup`` file."""

    model_config = ConfigDict(extra="forbid", strict=True)

    format: Literal["magi-memory-backup"] = BACKUP_FORMAT
    format_version: int = BACKUP_FORMAT_VERSION
    backup_id: str
    created_at: str
    magi_version: str = Field(min_length=1, max_length=100)
    encrypted: bool
    scope: list[
        Literal[
            "l0",
            "l1",
            "l2",
            "l3",
            "l4",
            "archives",
            "manual_entry_assets",
            "chat",
            "chat_attachments",
            "personas",
            "growth_memory",
            "emotional_state",
            "personal_tasks",
            "user_avatars",
        ]
    ]
    schema_revisions: dict[VaultDatabaseTarget, str]
    archive_schema_version: int = 1
    limitations: list[
        Literal[
            "device_credentials_and_caches_not_included",
            "source_evidence_may_be_unavailable",
            "raw_history_import_content_redacted",
        ]
    ]
    files: list[BackupFileRecord] = Field(min_length=2, max_length=MAX_BACKUP_FILE_COUNT)
    counts: dict[str, int] = Field(default_factory=dict)

    @field_validator("format_version")
    @classmethod
    def _supported_version(cls, value: int) -> int:
        if int(value) != BACKUP_FORMAT_VERSION:
            raise ValueError("Unsupported backup format version")
        return int(value)

    @field_validator("backup_id")
    @classmethod
    def _valid_backup_id(cls, value: str) -> str:
        try:
            parsed = uuid.UUID(value)
        except ValueError as exc:
            raise ValueError("Backup ID must be a UUID") from exc
        if parsed.version != 4 or str(parsed) != value:
            raise ValueError("Backup ID must be a canonical UUIDv4")
        return value

    @field_validator("created_at")
    @classmethod
    def _valid_created_at(cls, value: str) -> str:
        if not value.endswith("Z"):
            raise ValueError("Backup creation time must be UTC")
        try:
            parsed = datetime.fromisoformat(value[:-1] + "+00:00")
        except ValueError as exc:
            raise ValueError("Backup creation time is invalid") from exc
        if parsed.tzinfo != timezone.utc:
            raise ValueError("Backup creation time must be UTC")
        return value

    @model_validator(mode="after")
    def _unique_files_and_required_databases(self) -> "BackupManifest":
        paths = [record.path for record in self.files]
        if len(paths) != len(set(paths)):
            raise ValueError("Backup manifest contains duplicate file paths")
        required = {"databases/l1_events.db", "databases/memory.db"}
        if not required.issubset(paths):
            raise ValueError("Backup manifest is missing a required memory database")
        expected_scope = set(VAULT_SCOPE_ITEMS)
        if len(self.scope) != len(set(self.scope)) or set(self.scope) != expected_scope:
            raise ValueError("Backup manifest has an invalid restorable scope")
        expected_revisions = {"l1", "memory_shared"}
        present_purposes = {record.purpose for record in self.files}
        for purpose, (_archive_path, alembic_target, _count_key, _table) in VAULT_OPTIONAL_DATABASE_BY_PURPOSE.items():
            if purpose in present_purposes:
                expected_revisions.add(alembic_target)
        if set(self.schema_revisions) != expected_revisions:
            raise ValueError("Backup manifest has an invalid schema revision set")
        if any(not value or len(value) > 200 for value in self.schema_revisions.values()):
            raise ValueError("Backup manifest has an invalid schema revision")
        if set(self.counts) != BACKUP_COUNT_KEYS:
            raise ValueError("Backup manifest has an invalid record count set")
        if any(value < 0 for value in self.counts.values()):
            raise ValueError("Backup manifest contains a negative record count")
        if any(not re.fullmatch(r"[a-z0-9_]{1,100}", key) for key in self.counts):
            raise ValueError("Backup manifest contains an invalid record count key")
        if self.archive_schema_version != 1:
            raise ValueError("Backup manifest has an unsupported archive schema version")
        if tuple(self.limitations) != BACKUP_LIMITATIONS:
            raise ValueError("Backup manifest has an invalid limitations contract")
        if sum(record.size_bytes for record in self.files) > MAX_BACKUP_UNCOMPRESSED_BYTES:
            raise ValueError("Backup manifest exceeds the supported size")
        for record in self.files:
            if not _purpose_matches_path(record):
                raise ValueError("Backup manifest file purpose does not match its path")
        return self


def _is_safe_relative_subpath(relative: str, *, max_parts: int) -> bool:
    if not relative or relative.startswith("/") or "\\" in relative or "\x00" in relative:
        return False
    parts = relative.split("/")
    if not (1 <= len(parts) <= max_parts):
        return False
    for part in parts:
        if not part or part in {".", ".."} or len(part.encode("utf-8")) > 255:
            return False
        if any(ord(ch) < 32 for ch in part):
            return False
    return True


def _purpose_matches_path(record: BackupFileRecord) -> bool:
    if record.purpose == "l1":
        return record.path == "databases/l1_events.db"
    if record.purpose == "memory":
        return record.path == "databases/memory.db"
    if record.purpose in VAULT_OPTIONAL_DATABASE_BY_PURPOSE:
        expected_path = VAULT_OPTIONAL_DATABASE_BY_PURPOSE[record.purpose][0]
        return record.path == expected_path
    if record.purpose == "archive":
        match = re.fullmatch(r"archives/(?P<date>\d{4}-\d{2}-\d{2})\.db", record.path)
        if match is None:
            return False
        try:
            datetime.fromisoformat(match.group("date"))
        except ValueError:
            return False
        return True
    if record.purpose == "manual_entry_asset":
        match = re.fullmatch(
            r"assets/manual_entries/(?P<shard>[0-9a-f]{2})/"
            r"(?P<digest>[0-9a-f]{64})\.(?:gif|jpg|png|webp)",
            record.path,
        )
        return bool(
            match is not None
            and match.group("shard") == match.group("digest")[:2]
            and match.group("digest") == record.sha256
        )
    if record.purpose == "chat_attachment":
        if not record.path.startswith("assets/chat/"):
            return False
        return _is_safe_relative_subpath(record.path.removeprefix("assets/chat/"), max_parts=6)
    if record.purpose == "user_avatar":
        if not record.path.startswith("assets/user_avatars/"):
            return False
        return _is_safe_relative_subpath(
            record.path.removeprefix("assets/user_avatars/"), max_parts=1
        )
    return False


class SnapshotFile(BaseModel):
    """One staged file and its archive-facing metadata."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    source_path: Any
    archive_path: str
    purpose: BackupPurpose


class SnapshotBundle(BaseModel):
    """Private consistent cut used to build a backup or readable export."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    root: Any
    files: list[SnapshotFile]
    schema_revisions: dict[str, str]
    counts: dict[str, int]


class BackupInspection(BaseModel):
    """Validated restore candidate returned before destructive confirmation."""

    model_config = ConfigDict(extra="forbid")

    password_required: bool = False
    candidate_id: str | None = None
    fingerprint: str | None = None
    created_at: str | None = None
    magi_version: str | None = None
    encrypted: bool = False
    compatibility: Literal["compatible", "upgrade_required", "unsupported"] | None = None
    scope: list[str] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    expires_at: str | None = None


class RestoreCandidateMetadata(BaseModel):
    """Private immutable metadata for one inspected restore candidate."""

    model_config = ConfigDict(extra="forbid", strict=True)

    format: Literal["magi-memory-restore-candidate"] = "magi-memory-restore-candidate"
    format_version: Literal[1] = 1
    candidate_id: str
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    inspected_at: str
    expires_at: str
    archive_target: str = Field(min_length=1, max_length=4096)
    compatibility: Literal["compatible", "upgrade_required"]
    manifest: BackupManifest
    staged_files: list[BackupFileRecord] = Field(
        min_length=2,
        max_length=MAX_BACKUP_FILE_COUNT,
    )

    @field_validator("candidate_id")
    @classmethod
    def _valid_candidate_id(cls, value: str) -> str:
        try:
            parsed = uuid.UUID(value)
        except ValueError as exc:
            raise ValueError("Candidate ID must be a UUID") from exc
        if parsed.version != 4 or str(parsed) != value:
            raise ValueError("Candidate ID must be a canonical UUIDv4")
        return value

    @field_validator("inspected_at", "expires_at")
    @classmethod
    def _valid_candidate_timestamp(cls, value: str) -> str:
        if not value.endswith("Z"):
            raise ValueError("Candidate timestamp must be UTC")
        try:
            parsed = datetime.fromisoformat(value[:-1] + "+00:00")
        except ValueError as exc:
            raise ValueError("Candidate timestamp is invalid") from exc
        if parsed.tzinfo != timezone.utc:
            raise ValueError("Candidate timestamp must be UTC")
        return value

    @model_validator(mode="after")
    def _valid_staged_inventory(self) -> "RestoreCandidateMetadata":
        expected_paths = {record.path for record in self.manifest.files}
        staged_paths = [record.path for record in self.staged_files]
        if len(staged_paths) != len(set(staged_paths)) or set(staged_paths) != expected_paths:
            raise ValueError("Candidate staged files do not match the backup manifest")
        purposes = {record.path: record.purpose for record in self.manifest.files}
        if any(purposes[record.path] != record.purpose for record in self.staged_files):
            raise ValueError("Candidate staged file purposes are invalid")
        return self


__all__ = [
    "BACKUP_FORMAT",
    "BACKUP_FORMAT_VERSION",
    "BACKUP_COUNT_KEYS",
    "BACKUP_LIMITATIONS",
    "BackupPurpose",
    "EXPORT_FORMAT",
    "EXPORT_FORMAT_VERSION",
    "MAX_BACKUP_CONTAINER_BYTES",
    "MAX_BACKUP_FILE_COUNT",
    "MAX_BACKUP_MANIFEST_BYTES",
    "MAX_BACKUP_MEMBER_BYTES",
    "MAX_BACKUP_UNCOMPRESSED_BYTES",
    "VAULT_OPTIONAL_DATABASES",
    "VAULT_OPTIONAL_DATABASE_BY_PURPOSE",
    "VAULT_SCOPE_ITEMS",
    "VaultDatabaseTarget",
    "BackupFileRecord",
    "BackupInspection",
    "BackupManifest",
    "RestoreCandidateMetadata",
    "SnapshotBundle",
    "SnapshotFile",
    "utc_now_iso",
]
