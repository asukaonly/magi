"""Stream historical archives through live correction and forgetting governance."""

from __future__ import annotations

import asyncio

from collections import Counter
from collections.abc import Callable
from contextlib import asynccontextmanager
import heapq
import json
import math
from pathlib import Path
import re
from typing import Any, AsyncIterator, Literal

import aiosqlite

from ..evidence import L1RetrievalScope
from ..source_event_governance import business_source_references, chat_session_source_reference
from .progress import ArchiveCursors, ArchiveScan, Position, catalogue_signature, fingerprint
from .models import ArchiveEventFilter, ArchivedL1Evidence, ArchiveRecord, ArchiveSearchIssue, ArchiveSearchResult
from .ports import ArchiveGovernanceUnavailable

_ARCHIVE_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}\.db$")
_PAGE_SIZE = 64
_MAX_PAYLOAD_BYTES = 4 * 1024 * 1024
_RECALL_MAX_FILES = 8
_RECALL_MAX_L1_ROWS = 1024


@asynccontextmanager
async def _readonly(path: Path) -> AsyncIterator[aiosqlite.Connection]:
    absolute = await asyncio.to_thread(path.resolve)
    async with aiosqlite.connect(f"{absolute.as_uri()}?mode=ro", uri=True) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA query_only = ON")
        yield db


class ArchiveReader:
    """Search original retained text without rehydrating any active memory layer."""

    def __init__(self, *, archive_dir: Path, memory_db_path: str | Path) -> None:
        self._archive_dir = Path(archive_dir)
        self._cursors = ArchiveCursors()
        self._memory_db_path = Path(memory_db_path)

    async def search(
        self,
        *,
        query: str = "",
        limit: int = 20,
        offset: int = 0,
        event_ids: tuple[str, ...] | None = None,
        start_time: float | None = None,
        end_time: float | None = None,
        layer: Literal["l1", "l3"] | None = None,
        source_filters: tuple[str, ...] | None = None,
        accept_l1: ArchiveEventFilter | None = None,
        match_l1_text: Callable[[str], bool] | None = None,
        scan: ArchiveScan | None = None,
    ) -> ArchiveSearchResult:
        if not 1 <= limit <= 100 or not 0 <= offset <= 10000:
            raise ValueError("Archive pagination is out of bounds")
        if event_ids is not None and (
            not 1 <= len(event_ids) <= 100
            or any(not isinstance(event_id, str) or not 1 <= len(event_id) <= 512 for event_id in event_ids)
        ):
            raise ValueError("Archive event filters are out of bounds")
        normalized_event_ids = tuple(dict.fromkeys(event_ids)) if event_ids is not None else None
        normalized_query = query.casefold().strip()
        query_tokens = _query_tokens(normalized_query)

        def matches_text(content: object) -> bool:
            # Malformed rows are passed through for the normal validation report.
            return not isinstance(content, str) or match_l1_text is None or match_l1_text(content)

        normalized_sources = (
            {str(src).strip().casefold() for src in source_filters if str(src).strip()}
            if source_filters
            else None
        )
        issues: Counter[str] = Counter()
        retained: list[tuple[float, str, str, ArchiveRecord]] = []
        seen: set[bytes] = set()
        total = 0
        bounded = scan.bounded if scan is not None else match_l1_text is not None
        remaining_rows = _RECALL_MAX_L1_ROWS if bounded else None
        resume = Position()
        stop: Position | None = None
        signature = b""
        try:
            async with _readonly(self._memory_db_path) as governance:
                await governance.execute("BEGIN")
                # Validate the complete read policy even when there are no archives.
                await _blocked_references(governance, ())
                ranges = await _forget_ranges(governance)
                try:
                    paths = await asyncio.to_thread(
                        lambda: sorted((p for p in self._archive_dir.iterdir() if p.suffix == ".db"), reverse=True)
                    )
                except FileNotFoundError:
                    paths = []
                except OSError:
                    paths = []
                    issues["archive_unreadable"] += 1
                if scan is not None:
                    scan.total_candidate_files = len(paths)
                    if bounded:
                        signature = await asyncio.to_thread(catalogue_signature, paths)
                    resume, seen = self._cursors.resume(scan, signature)
                root = self._archive_dir.resolve()
                for index in range(resume.file_index, len(paths)):
                    if stop is not None:
                        break
                    if remaining_rows == 0 or (bounded and index - resume.file_index >= _RECALL_MAX_FILES):
                        stop = Position(index)
                        break
                    path = paths[index]
                    if scan is not None:
                        scan.scanned_files += 1
                    if (
                        not _ARCHIVE_NAME.fullmatch(path.name)
                        or path.is_symlink()
                        or not path.is_file()
                        or path.resolve().parent != root
                    ):
                        issues["archive_unsafe"] += 1
                        if bounded:
                            break
                        continue
                    try:
                        async with _readonly(path) as archive:
                            if match_l1_text is not None:
                                await archive.create_function("matches_recall_text", 1, matches_text, deterministic=True)
                            async with archive.execute(
                                "SELECT name FROM sqlite_master WHERE type = 'table'"
                            ) as cursor:
                                tables = {str(row[0]) for row in await cursor.fetchall()}
                            if not tables.intersection(
                                {"archived_l1_events", "archived_l3_summaries"}
                            ):
                                issues["archive_unreadable"] += 1
                                if bounded:
                                    break
                                continue
                            for candidate_layer, table, key in (
                                ("l1", "archived_l1_events", "event_id"),
                                ("l3", "archived_l3_summaries", "summary_id"),
                            ):
                                if index == resume.file_index and candidate_layer < resume.layer:
                                    continue
                                if layer is not None and candidate_layer != layer:
                                    continue
                                if table not in tables:
                                    continue
                                if candidate_layer != "l1" and (
                                    normalized_event_ids is not None or match_l1_text is not None
                                ):
                                    continue
                                if remaining_rows == 0:
                                    stop = Position(index, candidate_layer)
                                    break
                                event_filter = (
                                    f" WHERE {key} IN (SELECT value FROM json_each(?))"
                                    if normalized_event_ids is not None else ""
                                )
                                parameters: list[Any] = [_MAX_PAYLOAD_BYTES]
                                if normalized_event_ids is not None:
                                    parameters.append(json.dumps(normalized_event_ids))
                                projection = "CASE WHEN length(payload_json) <= ? THEN payload_json END"
                                scan_order = ""
                                if match_l1_text is not None:
                                    # Keep each ID so a newer, nonmatching revision still masks an older copy.
                                    projection = """CASE WHEN length(payload_json) > ? THEN NULL
                                        WHEN NOT json_valid(payload_json) THEN payload_json
                                        WHEN matches_recall_text(json_extract(payload_json, '$.content')) THEN payload_json
                                        ELSE 0 END"""
                                if remaining_rows is not None:
                                    if (index == resume.file_index and candidate_layer == resume.layer
                                            and resume.before_row is not None):
                                        event_filter += (" AND" if event_filter else " WHERE") + " rowid < ?"
                                        parameters.append(resume.before_row)
                                    scan_order = " ORDER BY rowid DESC LIMIT ?"
                                    parameters.append(remaining_rows)
                                last_row: int | None = None
                                async with archive.execute(
                                    f"SELECT rowid AS scan_row, {key}, archived_at, {projection} AS payload_json "
                                    f"FROM {table}{event_filter}{scan_order}",
                                    parameters,
                                ) as cursor:
                                    while rows := await cursor.fetchmany(_PAGE_SIZE):
                                        if remaining_rows is not None:
                                            remaining_rows -= len(rows)
                                        candidates: list[tuple[ArchiveRecord, tuple[str, ...]]] = []
                                        for row in rows:
                                            last_row = int(row["scan_row"])
                                            if scan is not None:
                                                scan.scanned_rows += 1
                                                archived_at = row["archived_at"]
                                                if isinstance(archived_at, (int, float)) and math.isfinite(archived_at):
                                                    if scan.oldest_scanned_ts is None or archived_at < scan.oldest_scanned_ts:
                                                        scan.oldest_scanned_ts = float(archived_at)
                                            identity = fingerprint(candidate_layer, str(row[key]))
                                            if identity in seen:
                                                continue
                                            seen.add(identity)
                                            if row["payload_json"] == 0:
                                                continue
                                            try:
                                                parsed = _record(candidate_layer, row, key, for_recall=accept_l1 is not None)
                                            except (ValueError, TypeError, KeyError, OverflowError):
                                                issues["record_invalid"] += 1
                                                continue
                                            if parsed is None:
                                                continue
                                            item, references = parsed
                                            item_end = item.period_end if item.period_end is not None else item.occurred_at
                                            if start_time is not None and item_end < float(start_time):
                                                continue
                                            if end_time is not None and item.occurred_at > float(end_time):
                                                continue
                                            if normalized_sources and item.source.casefold() not in normalized_sources:
                                                continue
                                            if normalized_query and not _matches_archive_query(
                                                item.content.casefold(),
                                                normalized_query,
                                                query_tokens,
                                            ):
                                                continue
                                            if any(
                                                start <= (item.period_end or item.occurred_at)
                                                and end >= item.occurred_at
                                                for start, end in ranges
                                            ):
                                                continue
                                            if isinstance(item, ArchivedL1Evidence) and accept_l1 and not accept_l1(item.event):
                                                continue
                                            candidates.append((item, references))
                                        try:
                                            blocked = await _blocked_references(
                                                governance,
                                                tuple(
                                                    ref for _, refs in candidates for ref in refs
                                                ),
                                            )
                                        except (aiosqlite.Error, OSError) as exc:
                                            raise ArchiveGovernanceUnavailable(
                                                "Archive governance is unavailable"
                                            ) from exc
                                        for item, references in candidates:
                                            if "*" in blocked or blocked.intersection(references):
                                                continue
                                            total += 1
                                            entry = (
                                                item.occurred_at,
                                                item.layer,
                                                item.record_id,
                                                item,
                                            )
                                            if len(retained) < offset + limit:
                                                heapq.heappush(retained, entry)
                                            elif entry[:3] > retained[0][:3]:
                                                heapq.heapreplace(retained, entry)
                                if remaining_rows == 0 and last_row is not None:
                                    async with archive.execute(
                                        f"SELECT 1 FROM {table} WHERE rowid < ? LIMIT 1", (last_row,),
                                    ) as more:
                                        if await more.fetchone():
                                            stop = Position(index, candidate_layer, last_row)
                                            break
                    except (aiosqlite.Error, OSError):
                        issues["archive_unreadable"] += 1
                        if remaining_rows is not None:
                            # Unread rows could mask revisions in an older batch.
                            break
                await governance.rollback()
        except ArchiveGovernanceUnavailable:
            raise
        except (aiosqlite.Error, OSError) as exc:
            raise ArchiveGovernanceUnavailable("Archive governance is unavailable") from exc
        if scan is not None:
            scan.errors += sum(issues.values())
            if stop is not None:
                self._cursors.suspend(scan, signature, stop, seen)
        ordered = sorted(retained, key=lambda row: row[:3], reverse=True)
        return ArchiveSearchResult(
            items=[row[3] for row in ordered[offset : offset + limit]],
            total=total,
            limit=limit,
            offset=offset,
            partial=bool(issues or stop),
            issues=[
                ArchiveSearchIssue(code=code, count=count) for code, count in sorted(issues.items())
            ],
        )


async def _blocked_references(db: aiosqlite.Connection, references: tuple[str, ...]) -> set[str]:
    """Apply source, claim and correction barriers in one authoritative snapshot."""
    candidates = json.dumps(sorted(set(references) | {"*"}))
    async with db.execute(
        """SELECT event_id FROM memory_source_event_tombstones
        WHERE event_id IN (SELECT value FROM json_each(?))
        UNION SELECT event_id FROM memory_projection_blocks
        WHERE event_id IN (SELECT value FROM json_each(?))
        UNION SELECT event_id FROM memory_forget_evidence_events
        WHERE event_id IN (SELECT value FROM json_each(?))
        UNION SELECT evidence.event_id FROM memory_correction_evidence_events evidence
        JOIN memory_corrections correction ON correction.correction_id = evidence.correction_id
        WHERE correction.state = 'active' AND correction.transition_cancelled_at IS NULL
          AND evidence.event_id IN (SELECT value FROM json_each(?))
        UNION SELECT '*' FROM memory_correction_evidence_fail_closed closed
        JOIN memory_corrections correction ON correction.correction_id = closed.correction_id
        WHERE correction.state = 'active' AND correction.transition_cancelled_at IS NULL
        UNION SELECT '*' FROM memory_forget_claim_rules WHERE evidence_fail_closed = 1""",
        (candidates, candidates, candidates, candidates),
    ) as cursor:
        return {str(row[0]) for row in await cursor.fetchall()}


async def _forget_ranges(db: aiosqlite.Connection) -> list[tuple[float, float]]:
    async with db.execute(
        "SELECT range_start, range_end FROM memory_time_range_forget_barriers"
    ) as cursor:
        return [(float(row[0]), float(row[1])) for row in await cursor.fetchall()]


def _record(
    layer: str, row: aiosqlite.Row, key: str, *, for_recall: bool
) -> tuple[ArchiveRecord, tuple[str, ...]] | None:
    payload = json.loads(row["payload_json"])
    if not isinstance(payload, dict):
        raise ValueError("Archive record must be an object")
    record_id = str(row[key])
    if layer == "l1":
        if payload["event_id"] != record_id:
            raise ValueError("Archive identity mismatch")
        if (
            L1RetrievalScope.from_value(payload["l1_retrieval_scope"])
            is L1RetrievalScope.AUDIT_ONLY
        ):
            return None
        references = [record_id]
        if payload.get("turn_id"):
            references.append(str(payload["turn_id"]))
        if payload.get("user_id") and payload.get("session_id"):
            references.append(
                chat_session_source_reference(
                    user_id=str(payload["user_id"]),
                    session_id=str(payload["session_id"]),
                )
            )
        references.extend(
            business_source_references(
                source=str(payload["source"]),
                event_type=str(payload["event_type"]),
                source_item_id=payload.get("source_item_id"),
                idempotency_key=payload.get("idempotency_key"),
            )
        )
        fields: dict[str, Any] = dict(
            record_id=record_id,
            layer="l1",
            content=payload["content"],
            source=payload["source"],
            event_type=payload["event_type"],
            occurred_at=payload["timestamp"],
            archived_at=row["archived_at"],
            evidence_event_ids=[record_id],
        )
        item = ArchivedL1Evidence(**fields, event=payload) if for_recall else ArchiveRecord(**fields)
        return item, tuple(references)
    summary = payload["summary"]
    if not isinstance(summary, dict) or summary["summary_id"] != record_id:
        raise ValueError("Archive summary identity mismatch")
    event_ids = summary["source_event_ids"]
    if not isinstance(event_ids, list) or any(
        not isinstance(item, str) or not item for item in event_ids
    ):
        raise ValueError("Archive summary evidence is invalid")
    links = payload["event_links"]
    if not isinstance(links, list) or any(
        not isinstance(link, dict) or not link.get("event_id") for link in links
    ):
        raise ValueError("Archive summary evidence links are invalid")
    references = tuple(dict.fromkeys(event_ids + [str(link["event_id"]) for link in links]))
    if not references:
        raise ValueError("Archive summary has no traceable evidence")
    item = ArchiveRecord(
        record_id=record_id,
        layer="l3",
        content=summary["content"],
        source="memory_summary",
        event_type=summary["summary_type"],
        occurred_at=summary["period_start"],
        period_end=summary["period_end"],
        archived_at=row["archived_at"],
        evidence_event_ids=list(references),
    )
    if item.period_end is None or item.period_end < item.occurred_at:
        raise ValueError("Archive summary period is invalid")
    return item, references


_TOKEN_RE = re.compile(r"[a-z0-9_]+|[\u4e00-\u9fff]+", re.IGNORECASE)


def _query_tokens(normalized_query: str) -> tuple[str, ...]:
    if not normalized_query:
        return ()
    tokens: list[str] = []
    for match in _TOKEN_RE.findall(normalized_query):
        if re.fullmatch(r"[\u4e00-\u9fff]+", match) and len(match) > 2:
            try:
                import jieba

                tokens.extend(tok.strip() for tok in jieba.cut_for_search(match) if len(tok.strip()) >= 2)
            except Exception:
                tokens.append(match)
        elif len(match) >= 2:
            tokens.append(match)
    return tuple(dict.fromkeys(tokens))


def _matches_archive_query(
    content_folded: str,
    normalized_query: str,
    tokens: tuple[str, ...],
) -> bool:
    if normalized_query in content_folded:
        return True
    if len(tokens) < 2:
        return False
    hits = sum(1 for tok in tokens if tok in content_folded)
    required = max(2, (len(tokens) + 1) // 2)
    return hits >= required
