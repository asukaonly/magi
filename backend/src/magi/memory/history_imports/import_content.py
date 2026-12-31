"""Build normalized documents, records and memory events for history imports."""

from __future__ import annotations

import hashlib
import re
import time
import unicodedata
from collections import Counter
from pathlib import Path

from ...identity import CANONICAL_LOCAL_USER
from ...plugins.history_importers import RegisteredHistoryImporter
from ...utils.calendar_timezone import local_calendar_timezone_id, with_calendar_timezone
from ..event_contracts import (
    AuthorType,
    ContentType,
    IngestTarget,
    MemoryDomain,
    MemoryEvent,
    RetentionClass,
    TomDepth,
)
from .import_contracts import (
    HISTORY_IMPORT_SOURCE,
    MARKDOWN_IMPORT_POLICY_VERSION,
    MAX_MARKDOWN_FILE_BYTES,
    MAX_MARKDOWN_FILES,
    MAX_MARKDOWN_TOTAL_BYTES,
    HistoryImportValidationError,
)
from .markdown_parser import DOCUMENT_AUTHOR, parse_markdown
from .models import (
    HistoryImportJob,
    HistoryImportRecord,
    ParsedHistorySource,
)


def _platform_import_fingerprint(
    registered: RegisteredHistoryImporter,
    resolved_paths: list[Path],
    start_month: str | None = None,
    end_month: str | None = None,
) -> str:
    """Hash selected archives outside the async service loop."""

    fingerprint_hash = hashlib.sha256()
    for part in (
        registered.connection_id,
        registered.plugin_id,
        registered.importer_id,
        registered.spec.format_version,
    ):
        fingerprint_hash.update(part.encode("utf-8"))
        fingerprint_hash.update(b"\x00")
    if start_month or end_month:
        for value in ("months", registered.spec.month_timezone, start_month, end_month):
            fingerprint_hash.update((value or "").encode("utf-8") + b"\x00")
    file_digests: list[bytes] = []
    for path in resolved_paths:
        file_hash = hashlib.sha256()
        with path.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                file_hash.update(chunk)
        file_digests.append(file_hash.digest())
    for file_digest in sorted(file_digests):
        fingerprint_hash.update(file_digest)
        fingerprint_hash.update(b"\x00")
    return fingerprint_hash.hexdigest()


def _parse_markdown_selection(
    paths: list[str],
    source_names: dict[str, str] | None = None,
) -> tuple[list[ParsedHistorySource], dict[str, str], str, list[str]]:
    """Read one bounded Markdown selection into deterministic preview inputs."""

    files = _expand_markdown_paths(paths)
    if source_names is not None:
        files = _unique_source_names(sorted(
            [(path, source_names[str(path)]) for path, _ in files],
            key=lambda item: item[1].casefold(),
        ))
    parsed_files: list[ParsedHistorySource] = []
    file_fingerprints: dict[str, str] = {}
    fingerprint_parts: list[bytes] = []
    total_bytes = 0
    calendar_timezone_id = local_calendar_timezone_id()
    if calendar_timezone_id is None:
        raise HistoryImportValidationError("history_import_timezone_unavailable")
    for path, source_name in files:
        size = int(path.stat().st_size)
        if size > MAX_MARKDOWN_FILE_BYTES:
            raise HistoryImportValidationError("markdown_file_too_large")
        total_bytes += size
        if total_bytes > MAX_MARKDOWN_TOTAL_BYTES:
            raise HistoryImportValidationError("markdown_selection_too_large")
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HistoryImportValidationError("markdown_not_utf8") from exc
        normalized_source_name = _normalized_relative_source_name(source_name)
        file_fingerprint = hashlib.sha256(
            normalized_source_name.encode("utf-8") + b"\x00" + raw
        ).hexdigest()
        file_fingerprints[source_name] = file_fingerprint
        parsed_files.append(
            parse_markdown(
                source_name=source_name,
                text=text,
                file_mtime=float(path.stat().st_mtime),
                calendar_timezone_id=calendar_timezone_id,
            )
        )
        fingerprint_parts.append(bytes.fromhex(file_fingerprint))
    fingerprint = hashlib.sha256(
        b"\x00".join([MARKDOWN_IMPORT_POLICY_VERSION, *fingerprint_parts])
    ).hexdigest()
    warnings = list(
        dict.fromkeys(warning for parsed in parsed_files for warning in parsed.warnings)
    )
    return parsed_files, file_fingerprints, fingerprint, warnings


def _expand_markdown_paths(paths: list[str]) -> list[tuple[Path, str]]:
    normalized = list(
        dict.fromkeys(str(value or "").strip() for value in paths if str(value or "").strip())
    )
    if not normalized:
        raise HistoryImportValidationError("markdown_selection_empty")
    selected: list[tuple[Path, str]] = []
    for raw_path in normalized:
        path = Path(raw_path).expanduser()
        if not path.exists():
            raise HistoryImportValidationError("markdown_path_missing")
        if path.is_file():
            if path.suffix.casefold() not in {".md", ".markdown"}:
                raise HistoryImportValidationError("markdown_extension_required")
            selected.append((path.resolve(), path.name))
            continue
        if not path.is_dir():
            raise HistoryImportValidationError("markdown_path_invalid")
        for child in sorted(path.rglob("*")):
            if (
                child.is_file()
                and child.suffix.casefold() in {".md", ".markdown"}
                and not any(part.startswith(".") for part in child.relative_to(path).parts)
            ):
                selected.append((child.resolve(), str(child.relative_to(path))))
    deduped: dict[str, tuple[Path, str]] = {}
    for path, source_name in selected:
        deduped[str(path)] = (path, source_name)
    files = _unique_source_names(sorted(deduped.values(), key=lambda item: item[1].casefold()))
    if not files:
        raise HistoryImportValidationError("markdown_files_not_found")
    if len(files) > MAX_MARKDOWN_FILES:
        raise HistoryImportValidationError("markdown_too_many_files")
    return files


def _platform_participant_id(
    *,
    registered: RegisteredHistoryImporter,
    source_id: str,
    raw_speaker_id: str,
) -> str:
    """Return an opaque host identity with the importer's declared scope."""

    if raw_speaker_id == DOCUMENT_AUTHOR:
        raise HistoryImportValidationError("history_importer_reserved_participant_id")
    identity_parts = [
        registered.connection_id,
        registered.plugin_id,
        registered.importer_id,
        registered.spec.format_version,
    ]
    if registered.spec.participant_identity_scope == "source":
        identity_parts.append(source_id)
    identity_parts.append(raw_speaker_id)
    digest = hashlib.sha256("\x00".join(identity_parts).encode("utf-8")).hexdigest()
    return f"hip_{digest[:32]}"


def _is_meaningful_imported_message(content: str) -> bool:
    normalized = re.sub(r"\s+", " ", content).strip()
    return len(normalized) >= 2 and bool(re.search(r"[A-Za-z0-9\u4e00-\u9fff]{2,}", normalized))


def _unique_source_names(
    files: list[tuple[Path, str]],
) -> list[tuple[Path, str]]:
    """Keep selection labels distinct without exposing full local paths."""

    label_counts = Counter(source_name.casefold() for _, source_name in files)
    used: set[str] = set()
    resolved: list[tuple[Path, str]] = []
    for path, source_name in files:
        candidate = source_name
        if label_counts[source_name.casefold()] > 1:
            safe_parts = [part for part in path.parts if part and part != path.anchor]
            for depth in range(2, min(len(safe_parts), 3) + 1):
                candidate = "/".join(safe_parts[-depth:])
                if candidate.casefold() not in used:
                    break
            else:
                candidate = source_name
        base_candidate = candidate
        suffix = 2
        while candidate.casefold() in used:
            candidate = f"{base_candidate} ({suffix})"
            suffix += 1
        used.add(candidate.casefold())
        resolved.append((path, candidate))
    return resolved


def _validate_included_sources(
    job: HistoryImportJob,
    included_source_ids: list[str],
    *,
    allow_empty: bool = False,
) -> list[str]:
    normalized = list(
        dict.fromkeys(
            str(item or "").strip() for item in included_source_ids if str(item or "").strip()
        )
    )
    if not normalized and not allow_empty:
        raise HistoryImportValidationError("history_import_selection_empty")
    known = set(job.source_ids)
    if any(item not in known for item in normalized):
        raise HistoryImportValidationError("history_import_selection_changed")
    return [item for item in job.source_ids if item in set(normalized)]


def _confirmation_payload(
    *,
    confirm_personal_writing: bool,
    included_source_ids: list[str] | None,
    self_participant_ids: list[str] | None,
) -> tuple[bool, tuple[str, ...] | None, tuple[str, ...]]:
    """Return the canonical identity of one in-flight confirmation request."""

    normalized_sources = (
        None
        if included_source_ids is None
        else tuple(
            sorted(
                {str(item or "").strip() for item in included_source_ids if str(item or "").strip()}
            )
        )
    )
    normalized_participants = tuple(
        sorted(
            {
                str(item or "").strip()
                for item in (self_participant_ids or [])
                if str(item or "").strip()
            }
        )
    )
    return (
        bool(confirm_personal_writing),
        normalized_sources,
        normalized_participants,
    )


def _build_records(
    *,
    job_id: str,
    file_fingerprints: dict[str, str],
    parsed_files: list[ParsedHistorySource],
    now: float,
    importer_identity: tuple[str, str, str, str] | None = None,
    missing_timestamp_anchor: float | None = None,
) -> list[HistoryImportRecord]:
    records: list[HistoryImportRecord] = []
    for parsed in parsed_files:
        if importer_identity is None:
            file_fingerprint = file_fingerprints[parsed.source_name]
            session_identity = f"{file_fingerprint}\x00{parsed.session_key}"
        else:
            connection_id, plugin_id, importer_id, format_version = importer_identity
            session_identity = "\x00".join(
                (
                    connection_id,
                    plugin_id,
                    importer_id,
                    format_version,
                    parsed.source_id,
                    parsed.session_key,
                )
            )
            file_fingerprint = hashlib.sha256(session_identity.encode("utf-8")).hexdigest()
        session_digest = hashlib.sha256(session_identity.encode("utf-8")).hexdigest()[:24]
        session_id = f"history_{session_digest}"
        ordered_records = sorted(parsed.records, key=lambda item: int(item.get("source_order", 0)))
        known_times = [
            (index, float(item["event_at"]))
            for index, item in enumerate(ordered_records)
            if item.get("event_at") is not None
        ]
        for session_seq, item in enumerate(ordered_records):
            if importer_identity is None:
                identity = "\x00".join(
                    (
                        file_fingerprint,
                        parsed.session_key,
                        str(session_seq),
                        str(item["speaker_name"]),
                        str(item["content"]),
                    )
                )
            else:
                identity = "\x00".join(
                    (
                        *importer_identity,
                        parsed.source_id,
                        parsed.session_key,
                        str(item["message_key"]),
                    )
                )
            source_digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
            source_record_key = f"hisr_{source_digest[:32]}"
            event_digest = hashlib.sha256(
                f"history-event\x00{source_record_key}".encode("utf-8")
            ).hexdigest()
            job_record_digest = hashlib.sha256(
                f"{job_id}\x00{source_record_key}".encode("utf-8")
            ).hexdigest()
            event_at = item.get("event_at")
            if event_at is None:
                event_at = _ordered_timestamp_anchor(
                    session_seq=session_seq,
                    known_times=known_times,
                    fallback=(
                        missing_timestamp_anchor if missing_timestamp_anchor is not None else now
                    ),
                )
            records.append(
                HistoryImportRecord(
                    job_record_id=f"hijr_{job_record_digest[:32]}",
                    job_id=job_id,
                    source_record_key=source_record_key,
                    file_fingerprint=file_fingerprint,
                    source_id=parsed.source_id,
                    source_name=parsed.source_name,
                    source_kind=parsed.detected_kind,
                    parsed_session_key=parsed.session_key,
                    session_id=session_id,
                    session_seq=session_seq,
                    speaker_id=str(item.get("speaker_id") or item["speaker_name"]),
                    speaker_name=str(item["speaker_name"]),
                    source_role=str(item.get("source_role") or "unknown"),
                    message_key=str(item.get("message_key") or session_seq),
                    parent_message_key=(
                        str(item["parent_message_key"])
                        if item.get("parent_message_key") is not None
                        else None
                    ),
                    content=str(item["content"]),
                    event_at=float(event_at),
                    timestamp_confidence=str(item["timestamp_confidence"]),
                    timestamp_anchor_source=str(item["timestamp_anchor_source"]),
                    calendar_timezone_id=str(item["calendar_timezone_id"]),
                    meaningful=bool(item["meaningful"]),
                    event_id=f"hi_{event_digest[:32]}",
                    created_at=now,
                    updated_at=now,
                )
            )
    records.sort(key=lambda item: (item.session_id, item.session_seq))
    return records


def _ordered_timestamp_anchor(
    *,
    session_seq: int,
    known_times: list[tuple[int, float]],
    fallback: float,
) -> float:
    """Place an undated record near declared neighbors without claiming exact time."""

    previous = [item for item in known_times if item[0] < session_seq]
    if previous:
        previous_seq, previous_time = previous[-1]
        return previous_time + ((session_seq - previous_seq) / 1_000_000)
    following = [item for item in known_times if item[0] > session_seq]
    if following:
        following_seq, following_time = following[0]
        return following_time - ((following_seq - session_seq) / 1_000_000)
    return fallback + (session_seq / 1_000_000)


def _memory_event_for_record(record: HistoryImportRecord) -> MemoryEvent:
    is_user = record.speaker_role == "user" and record.source_role in {"user", "unknown"}
    author_type = (
        AuthorType.ASSISTANT.label
        if record.source_role == "assistant"
        else AuthorType.USER.label if is_user else AuthorType.EXTERNAL.label
    )
    source_kind = record.source_kind
    now = time.time()
    return MemoryEvent(
        event_id=record.event_id,
        correlation_id=f"history-import:{record.source_record_key}",
        timestamp=float(record.event_at),
        created_at=now,
        event_type=f"history_import.{source_kind}",
        source=HISTORY_IMPORT_SOURCE,
        source_item_id=record.source_record_key,
        memory_domain=(MemoryDomain.USER_AUTHORED if is_user else MemoryDomain.INTERACTION),
        ingest_target=IngestTarget.L1_ONLY,
        cognition_eligible=is_user,
        tom_depth=TomDepth.NONE,
        retention_class=RetentionClass.COMPRESSIBLE,
        session_id=record.session_id,
        turn_id=None,
        session_seq=record.session_seq,
        user_id=str(CANONICAL_LOCAL_USER),
        task_id=None,
        content=record.content,
        author_type=author_type,
        content_type=ContentType.TEXT.label,
        importance_score=0.72 if is_user else 0.3,
        level=0,
        idempotency_key=f"history-import:{record.source_record_key}",
        metadata_json=with_calendar_timezone(
            {
                "history_import": {
                    "source_record_key": record.source_record_key,
                    "file_fingerprint": record.file_fingerprint,
                    "source_id": record.source_id,
                    "source_name": record.source_name,
                    "source_kind": record.source_kind,
                    "speaker_id": record.speaker_id,
                    "speaker_name": record.speaker_name,
                    "message_key": record.message_key,
                    "parent_message_key": record.parent_message_key,
                    "speaker_role": record.speaker_role,
                    "source_role": record.source_role,
                    "timestamp_confidence": record.timestamp_confidence,
                    "timestamp_anchor_source": record.timestamp_anchor_source,
                    "historical": True,
                },
                "l2_batch_owner": f"history-import:{record.session_id}",
                "l2_batch_max_events": 40,
                "l2_batch_min_ready_events": 20,
                "l2_batch_max_wait_seconds": 1,
            },
            calendar_timezone_id=record.calendar_timezone_id,
        ),
    )


def _normalized_relative_source_name(source_name: str) -> str:
    return unicodedata.normalize("NFKC", str(source_name)).replace("\\", "/").strip()
