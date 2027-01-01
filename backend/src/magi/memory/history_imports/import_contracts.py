"""Limits, errors and source identities shared by history imports."""

from __future__ import annotations

from typing import Literal

from magi_plugin_sdk.history_imports import (
    HISTORY_IMPORT_PARSE_TIMEOUT_SECONDS,
    MAX_HISTORY_IMPORT_TOTAL_CONTENT_CHARS,
    MAX_HISTORY_IMPORT_TOTAL_RECORDS,
)

MAX_MARKDOWN_FILES = 50


MAX_MARKDOWN_FILE_BYTES = 5 * 1024 * 1024


MAX_MARKDOWN_TOTAL_BYTES = 25 * 1024 * 1024


QUICK_TARGET_RECORDS = 200


QUICK_MAX_RECORDS = 500


RAW_BATCH_SIZE = 100


PROJECTION_BATCH_SIZE = 40


SOURCE_PREVIEW_MAX_RECORDS = 200


SOURCE_PREVIEW_MAX_CHARS = 48_000


MAX_IMPORTER_TOTAL_RECORDS = MAX_HISTORY_IMPORT_TOTAL_RECORDS


MAX_IMPORTER_TOTAL_CONTENT_CHARS = MAX_HISTORY_IMPORT_TOTAL_CONTENT_CHARS


MAX_STORED_IMPORT_WARNINGS = 200


IMPORTER_PARSE_TIMEOUT_SECONDS = HISTORY_IMPORT_PARSE_TIMEOUT_SECONDS


IMPORTER_PARSE_SHUTDOWN_GRACE_SECONDS = 1.0


MAX_CONCURRENT_IMPORTER_PARSERS = 2


HISTORY_IMPORT_SOURCE = "history_import"

MARKDOWN_IMPORT_POLICY_VERSION = b"personal-writing-v2"


def import_message_key(
    metadata: object, field: Literal["message_key", "parent_message_key"] = "message_key",
) -> str | None:
    """Read the exact importer identity from stored or projected metadata."""
    history = metadata.get(HISTORY_IMPORT_SOURCE) if isinstance(metadata, dict) else None
    value = history.get(field) if isinstance(history, dict) else None
    return value if isinstance(value, str) and value else None


class HistoryImportError(RuntimeError):
    """Base error carrying a stable reader-facing reason code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class HistoryImportNotFoundError(HistoryImportError):
    def __init__(self) -> None:
        super().__init__("history_import_not_found")


class HistoryImportValidationError(HistoryImportError):
    pass


class _HistoryImportEpochChanged(RuntimeError):
    pass


class _HistoryImporterOutputInvalid(RuntimeError):
    pass


class _HistoryImporterOutputTooLarge(_HistoryImporterOutputInvalid):
    pass


_MISSING_IMPORT_FIELD = object()


_PARSE_RESULT_FIELDS = ("sources", "warnings")


_SOURCE_FIELDS = (
    "source_id",
    "source_name",
    "session_key",
    "detected_kind",
    "records",
    "warnings",
)


_RECORD_FIELDS = (
    "message_key",
    "source_order",
    "speaker_id",
    "speaker_name",
    "role_hint",
    "content",
    "occurred_at",
    "timestamp_confidence",
    "parent_message_key",
)
