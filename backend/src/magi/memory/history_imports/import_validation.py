"""Validate plugin output and bound history-import input sizes."""

from __future__ import annotations

import asyncio
import inspect
import re
from datetime import datetime
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from magi_plugin_sdk import HistoryImportParseResult
from magi_plugin_sdk.history_imports import (
    MAX_HISTORY_IMPORT_CONTENT_LENGTH,
    MAX_HISTORY_IMPORT_RECORDS_PER_SOURCE,
    MAX_HISTORY_IMPORT_SOURCE_WARNINGS,
    MAX_HISTORY_IMPORT_SOURCES,
    MAX_HISTORY_IMPORT_WARNING_LENGTH,
    MAX_HISTORY_IMPORT_WARNINGS,
    MonthRangeHistoryImporter,
)
from pydantic import BaseModel, ValidationError

from ...plugins.history_importers import RegisteredHistoryImporter
from .import_contracts import (
    _MISSING_IMPORT_FIELD,
    _PARSE_RESULT_FIELDS,
    _RECORD_FIELDS,
    _SOURCE_FIELDS,
    MAX_IMPORTER_TOTAL_CONTENT_CHARS,
    MAX_IMPORTER_TOTAL_RECORDS,
    MAX_STORED_IMPORT_WARNINGS,
    HistoryImportValidationError,
    _HistoryImporterOutputInvalid,
    _HistoryImporterOutputTooLarge,
)


def _validate_month_range(
    registered: RegisteredHistoryImporter,
    start_month: str | None,
    end_month: str | None,
) -> None:
    """Reject unsupported or malformed bounds before invoking plugin code."""
    if start_month is None and end_month is None:
        return
    zone = registered.spec.month_timezone
    if (
        not zone
        or any(
            value.startswith("0000") or not re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", value)
            for value in (start_month, end_month) if value is not None
        )
        or (start_month is not None and end_month is not None and start_month > end_month)
    ):
        raise HistoryImportValidationError("history_importer_invalid_month_range")
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise HistoryImportValidationError("history_importer_invalid_month_range") from exc


def _run_history_importer_in_worker(
    registered: RegisteredHistoryImporter,
    resolved_paths: list[Path],
    start_month: str | None = None,
    end_month: str | None = None,
) -> Any:
    """Run synchronous or asynchronous parser code inside one worker thread."""

    if start_month or end_month:
        parser = cast(MonthRangeHistoryImporter, registered.importer)
        result = parser.parse(resolved_paths, start_month=start_month, end_month=end_month)
    else:
        result = registered.importer.parse(resolved_paths)
    if inspect.isawaitable(result):
        result = asyncio.run(_await_history_importer_result(result))
    parsed = _revalidate_importer_output(result)
    if (start_month or end_month) and registered.spec.month_timezone:
        # A parser cannot override a user's preview scope, even for a single record.
        zone = ZoneInfo(registered.spec.month_timezone)
        for source in parsed.sources:
            for record in source.records:
                if record.occurred_at is None:
                    raise _HistoryImporterOutputInvalid
                try:
                    instant = datetime.fromtimestamp(record.occurred_at, zone)
                except (OverflowError, ValueError, OSError) as exc:
                    raise _HistoryImporterOutputInvalid from exc
                month = f"{instant.year:04d}-{instant.month:02d}"
                if (start_month and month < start_month) or (end_month and month > end_month):
                    raise _HistoryImporterOutputInvalid
    return parsed


async def _await_history_importer_result(result: Any) -> Any:
    """Await a parser result inside the worker thread's private event loop."""

    return await result


def _validate_importer_paths(
    paths: list[str],
    registered: RegisteredHistoryImporter,
) -> list[Path]:
    normalized = list(
        dict.fromkeys(str(value or "").strip() for value in paths if str(value or "").strip())
    )
    if not normalized:
        raise HistoryImportValidationError("history_import_selection_empty")
    if len(normalized) > 10:
        raise HistoryImportValidationError("history_importer_too_many_files")
    accepted = {f".{value}" for value in registered.spec.accepted_extensions}
    resolved: list[Path] = []
    total_bytes = 0
    for raw_path in normalized:
        path = Path(raw_path).expanduser()
        if not path.is_file():
            raise HistoryImportValidationError("history_importer_file_required")
        if path.suffix.casefold() not in accepted:
            raise HistoryImportValidationError("history_importer_extension_not_supported")
        total_bytes += int(path.stat().st_size)
        if total_bytes > 250 * 1024 * 1024:
            raise HistoryImportValidationError("history_importer_selection_too_large")
        resolved.append(path.resolve())
    return resolved


def _revalidate_importer_output(value: Any) -> HistoryImportParseResult:
    """Rebuild plugin output from plain data before trusting SDK invariants."""

    try:
        plain_value = _bounded_history_import_payload(value)
    except _HistoryImporterOutputInvalid:
        raise
    except Exception as exc:
        raise _HistoryImporterOutputInvalid from exc
    return HistoryImportParseResult.model_validate(plain_value)


def _bounded_history_import_payload(value: Any) -> dict[str, Any]:
    """Copy only the declared importer schema while enforcing budgets first."""

    payload = _known_import_fields(value, _PARSE_RESULT_FIELDS)
    sources = _import_sequence(_required_import_field(payload, "sources"))
    if len(sources) > MAX_HISTORY_IMPORT_SOURCES:
        raise _HistoryImporterOutputTooLarge
    payload["warnings"] = _bounded_importer_warnings(
        payload.get("warnings", []),
        maximum=MAX_HISTORY_IMPORT_WARNINGS,
    )

    total_records = 0
    total_content_chars = 0
    copied_sources: list[dict[str, Any]] = []
    for source_value in sources:
        source = _known_import_fields(source_value, _SOURCE_FIELDS)
        records = _import_sequence(_required_import_field(source, "records"))
        if len(records) > MAX_HISTORY_IMPORT_RECORDS_PER_SOURCE:
            raise _HistoryImporterOutputTooLarge
        total_records += len(records)
        if total_records > MAX_IMPORTER_TOTAL_RECORDS:
            raise _HistoryImporterOutputTooLarge
        source["warnings"] = _bounded_importer_warnings(
            source.get("warnings", []),
            maximum=MAX_HISTORY_IMPORT_SOURCE_WARNINGS,
        )

        copied_records: list[dict[str, Any]] = []
        for record_value in records:
            record = _known_import_fields(record_value, _RECORD_FIELDS)
            content = _required_import_field(record, "content")
            if not isinstance(content, str):
                raise _HistoryImporterOutputInvalid
            content_length = len(content)
            if content_length > MAX_HISTORY_IMPORT_CONTENT_LENGTH:
                raise _HistoryImporterOutputTooLarge
            total_content_chars += content_length
            if total_content_chars > MAX_IMPORTER_TOTAL_CONTENT_CHARS:
                raise _HistoryImporterOutputTooLarge
            copied_records.append(record)
        source["records"] = copied_records
        copied_sources.append(source)
    payload["sources"] = copied_sources
    return payload


def _known_import_fields(value: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    if isinstance(value, BaseModel):
        source = value.__dict__
    elif type(value) is dict:  # Only built-in mappings may supply fields.
        source = value
    else:
        raise _HistoryImporterOutputInvalid
    return {field: source[field] for field in fields if field in source}


def _required_import_field(payload: dict[str, Any], field: str) -> Any:
    value = payload.get(field, _MISSING_IMPORT_FIELD)
    if value is _MISSING_IMPORT_FIELD:
        raise _HistoryImporterOutputInvalid
    return value


def _import_sequence(value: Any) -> list[Any] | tuple[Any, ...]:
    # Exact built-ins exclude plugin-defined containers with untrusted length behavior.
    if type(value) not in {list, tuple}:
        raise _HistoryImporterOutputInvalid
    return value


def _bounded_importer_warnings(value: Any, *, maximum: int) -> list[Any]:
    warnings = _import_sequence(value)
    if len(warnings) > maximum:
        raise _HistoryImporterOutputTooLarge
    copied: list[Any] = []
    for warning in warnings:
        if isinstance(warning, str) and len(warning) > MAX_HISTORY_IMPORT_WARNING_LENGTH:
            raise _HistoryImporterOutputTooLarge
        copied.append(warning)
    return copied


def _validation_error_is_size_limit(exc: ValidationError) -> bool:
    return any(
        str(error.get("type") or "") in {"too_long", "string_too_long"}
        for error in exc.errors(include_url=False)
    )


def _bounded_import_warnings(warnings: list[str]) -> list[str]:
    unique = list(dict.fromkeys(warnings))
    if len(unique) <= MAX_STORED_IMPORT_WARNINGS:
        return unique
    return [
        *unique[: MAX_STORED_IMPORT_WARNINGS - 1],
        f"history_import_warnings_truncated:{len(unique)}",
    ]
