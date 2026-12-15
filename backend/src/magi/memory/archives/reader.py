"""Stream historical archives through live correction and forgetting governance."""

from __future__ import annotations

import asyncio
from dataclasses import replace
import sqlite3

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
from ..retrieval_budget import DEFAULT_BUDGET, ReadMeter
from ..retained_governance import (
    blocked_source_references, history_references, source_forget_ranges, withdrawn_source_references,
)
from ..source_event_projection import with_source_details
from magi_plugin_sdk.storage_models.event_history import EventHistoryQuery

from .progress import ArchiveCursorExpired, ArchiveScan, Position, catalogue_signature
from .revisions import ArchiveRevisions
from .models import (
    ArchiveEventFilter, ArchivedL1Evidence, ArchiveIssueCode,
    ArchiveRecord, ArchiveSearchIssue, ArchiveSearchResult,
)
from .catalogue import ARCHIVE_NAME, MAX_PAYLOAD_BYTES, ArchiveCatalogue, load_originals, snapshot
from .ports import ArchiveGovernanceUnavailable

_PAGE_SIZE = 64
_RECALL_MAX_FILES = DEFAULT_BUDGET.max_files
_RECALL_MAX_L1_ROWS = DEFAULT_BUDGET.max_records
_LOCAL_WINDOW = DEFAULT_BUDGET.max_encodings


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
        self._revisions = ArchiveRevisions(b"")
        self._catalogue = ArchiveCatalogue()
        self._memory_db_path = Path(memory_db_path)

    async def history_revision(self) -> bytes:
        def revision() -> bytes:
            paths = sorted(self._archive_dir.glob("*.db"), reverse=True)
            return catalogue_signature(paths)
        return await asyncio.to_thread(revision)

    async def close(self) -> None:
        await self._catalogue.close()
        previous, self._revisions = self._revisions, ArchiveRevisions(b"")
        await previous.close()

    async def _bind(self, signature: bytes) -> ArchiveRevisions:
        if self._revisions.signature == signature:
            return self._revisions
        current = ArchiveRevisions(signature)
        previous, self._revisions = self._revisions, current
        await previous.close()
        return current

    async def _owner_page(
        self, spec: EventHistoryQuery, ids: tuple[str, ...] | None, accept: ArchiveEventFilter, limit: int,
    ) -> ArchiveSearchResult:
        """Seek by occurrence, then check current owner access before releasing any content."""
        items: list[ArchiveRecord] = []
        issues: Counter[ArchiveIssueCode] = Counter()
        try:
            state = await asyncio.to_thread(snapshot, self._archive_dir)
            async with _readonly(self._memory_db_path) as governance:
                await governance.execute("BEGIN")
                ranges = await source_forget_ranges(governance)
                while len(items) < limit:
                    size = min(_PAGE_SIZE, limit - len(items)) if not spec.text else _PAGE_SIZE
                    page = await asyncio.to_thread(self._catalogue.page, state, spec, ids, size)
                    if not page:
                        break
                    rows = await asyncio.to_thread(load_originals, state, page)
                    candidates: list[tuple[ArchiveRecord, tuple[str, ...]]] = []
                    for position, row in zip(page, rows, strict=True):
                        try:
                            parsed = _record("l1", row, "event_id", for_recall=True)
                        except (ValueError, TypeError, KeyError, OverflowError):
                            issues["record_invalid"] += 1
                            continue
                        if parsed is None:
                            continue
                        record, _ = parsed
                        if not isinstance(record, ArchivedL1Evidence) or record.occurred_at != position.timestamp:
                            issues["record_invalid"] += 1
                            continue
                        if any(start <= record.occurred_at <= end for start, end in ranges):
                            continue
                        if record.event.get("user_id") == spec.user_id and accept(record.event):
                            candidates.append(parsed)
                    blocked = await withdrawn_source_references(
                        governance, tuple(ref for _, refs in candidates for ref in refs),
                    )
                    if "*" in blocked:
                        return ArchiveSearchResult(items=[], total=0, limit=limit, offset=0, partial=True)
                    items.extend(record for record, refs in candidates if blocked.isdisjoint(refs))
                    if len(page) < size:
                        break
                    spec = replace(spec, seek=(page[-1].timestamp, page[-1].key))
            if state.revision != await self.history_revision():
                raise ArchiveGovernanceUnavailable("Archive changed while reading")
        except (sqlite3.Error, OSError) as exc:
            raise ArchiveGovernanceUnavailable("Archive page unavailable") from exc
        return ArchiveSearchResult(
            items=items[:limit], total=min(len(items), limit), limit=limit, offset=0, partial=bool(issues),
            issues=[ArchiveSearchIssue(code=code, count=count) for code, count in sorted(issues.items())],
        )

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
        owner_history: EventHistoryQuery | None = None,
    ) -> ArchiveSearchResult:
        if owner_history and (layer != "l1" or accept_l1 is None or offset):
            raise ValueError("Owner archives require a governed L1 keyset read")
        if not 1 <= limit <= 100 or not 0 <= offset <= 10000:
            raise ValueError("Archive pagination is out of bounds")
        if event_ids is not None and (
            not 1 <= len(event_ids) <= 100
            or any(not isinstance(event_id, str) or not 1 <= len(event_id) <= 512 for event_id in event_ids)
        ):
            raise ValueError("Archive event filters are out of bounds")
        normalized_event_ids = tuple(dict.fromkeys(event_ids)) if event_ids is not None else None
        if owner_history is not None and accept_l1 is not None:
            return await self._owner_page(owner_history, normalized_event_ids, accept_l1, limit)
        normalized_query = query.casefold().strip()
        query_tokens = _query_tokens(normalized_query)

        def matches_text(content: object, projected: object) -> bool:
            # Offline indexing preserves the original content. Only rows with a
            # bounded projection need identity checks before text prefiltering.
            if isinstance(projected, str) and isinstance(content, str):
                event = json.loads(projected)
                if isinstance(event, dict):
                    content = with_source_details(event)["content"]
            # Malformed rows are passed through for the normal validation report.
            return not isinstance(content, str) or match_l1_text is None or match_l1_text(content)

        normalized_sources = (
            {str(src).strip().casefold() for src in source_filters if str(src).strip()}
            if source_filters
            else None
        )
        issues: Counter[ArchiveIssueCode] = Counter()
        retained: list[tuple[bool, float, str, str, ArchiveRecord]] = []
        total = 0
        bounded = scan.bounded if scan is not None else match_l1_text is not None
        remaining_rows = _RECALL_MAX_L1_ROWS if bounded else None
        meter = ReadMeter()
        resume = Position()
        stop: Position | None = None
        # Indexed vectors participate even when the same window contains literal hits.
        ranker = scan.ranker if scan is not None and accept_l1 is not None else None
        local = ranker is not None
        local_rows: list[ArchivedL1Evidence] = []
        checkpoint: Position | None = None
        overflow = False
        signature = b""
        try:
            async with _readonly(self._memory_db_path) as governance:
                await governance.execute("BEGIN")
                # Validate the complete read policy even when there are no archives.
                await blocked_source_references(governance, ())
                ranges = await source_forget_ranges(governance)
                try:
                    paths = await asyncio.to_thread(
                        lambda: sorted((p for p in self._archive_dir.iterdir() if p.suffix == ".db"), reverse=True)
                    )
                except FileNotFoundError:
                    paths = []
                except OSError:
                    paths = []
                    issues["archive_unreadable"] += 1
                signature = await asyncio.to_thread(catalogue_signature, paths)
                revisions = await self._bind(signature)
                if scan is not None:
                    scan.total_candidate_files = len(paths)
                    resume = revisions.cursors.resume(scan, signature)
                if self._archive_dir.is_symlink():
                    raise ArchiveGovernanceUnavailable("Archive root unavailable")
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
                        not ARCHIVE_NAME.fullmatch(path.name)
                        or path.is_symlink()
                        or not path.is_file()
                        or path.resolve().parent != root
                    ):
                        issues["archive_unsafe"] += 1
                        if scan is not None or accept_l1 is not None:
                            break
                        continue
                    try:
                        async with _readonly(path) as archive:
                            if match_l1_text is not None and not local:
                                await archive.create_function("matches_recall_text", 2, matches_text, deterministic=True)
                            async with archive.execute(
                                "SELECT name FROM sqlite_master WHERE type = 'table'"
                            ) as cursor:
                                tables = {str(row[0]) for row in await cursor.fetchall()}
                            if not tables.intersection(
                                {"archived_l1_events", "archived_l3_summaries"}
                            ):
                                issues["archive_unreadable"] += 1
                                if scan is not None or accept_l1 is not None:
                                    break
                                continue
                            for candidate_layer, table, key in (
                                ("l1", "archived_l1_events", "event_id"),
                                ("l3", "archived_l3_summaries", "summary_id"),
                            ):
                                if stop is not None:
                                    break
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
                                parameters: list[Any] = [MAX_PAYLOAD_BYTES]
                                if normalized_event_ids is not None:
                                    parameters.append(json.dumps(normalized_event_ids))
                                projection = "CASE WHEN length(CAST(payload_json AS BLOB)) <= ? THEN payload_json END"
                                scan_order = ""
                                if match_l1_text is not None and not local:
                                    # Keep each ID so a newer, nonmatching revision still masks an older copy.
                                    projection = """CASE WHEN length(CAST(payload_json AS BLOB)) > ? THEN NULL
                                        WHEN NOT json_valid(payload_json) THEN payload_json
                                        WHEN matches_recall_text(json_extract(payload_json, '$.content'),
                                            CASE WHEN json_type(payload_json, '$.metadata_json.projection.source_details')='array'
                                                 THEN payload_json END) THEN payload_json
                                        ELSE 0 END"""
                                if remaining_rows is not None or scan is not None:
                                    if (index == resume.file_index and candidate_layer == resume.layer
                                            and resume.before_row is not None):
                                        event_filter += (" AND" if event_filter else " WHERE") + " rowid < ?"
                                        parameters.append(resume.before_row)
                                    scan_order = " ORDER BY rowid DESC"
                                    if remaining_rows is not None:
                                        scan_order += " LIMIT ?"
                                        parameters.append(remaining_rows)
                                last_row: int | None = None
                                async with archive.execute(
                                    f"SELECT rowid AS scan_row, {key}, archived_at, {projection} AS payload_json "
                                    f"FROM {table}{event_filter}{scan_order}",
                                    parameters,
                                ) as cursor:
                                    while True:
                                        size = min(_PAGE_SIZE, _LOCAL_WINDOW - len(local_rows)) if local and not checkpoint else _PAGE_SIZE
                                        rows = list(await cursor.fetchmany(size))
                                        if not rows:
                                            break
                                        if remaining_rows is not None:
                                            remaining_rows -= len(rows)
                                        shadowed = await revisions.shadowed(
                                            candidate_layer, index, [str(row[key]) for row in rows],
                                        ) if len(paths) > 1 else set()
                                        candidates: list[tuple[ArchiveRecord, tuple[str, ...], bool]] = []
                                        for row in rows:
                                            last_row = int(row["scan_row"])
                                            if scan is not None:
                                                meter.charge(row["payload_json"])
                                                scan.scanned_rows += 1
                                                archived_at = row["archived_at"]
                                                if isinstance(archived_at, (int, float)) and math.isfinite(archived_at):
                                                    if scan.oldest_scanned_ts is None or archived_at < scan.oldest_scanned_ts:
                                                        scan.oldest_scanned_ts = float(archived_at)
                                            if str(row[key]) in shadowed or row["payload_json"] == 0:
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
                                            lexical = not normalized_query or _matches_archive_query(
                                                item.content.casefold(), normalized_query, query_tokens,
                                            )
                                            if not lexical and not (local and isinstance(item, ArchivedL1Evidence)):
                                                continue
                                            if any(
                                                start <= (item.period_end or item.occurred_at)
                                                and end >= item.occurred_at
                                                for start, end in ranges
                                            ):
                                                continue
                                            if isinstance(item, ArchivedL1Evidence) and accept_l1 and not accept_l1(item.event):
                                                continue
                                            candidates.append((item, references, lexical))
                                        try:
                                            blocked = await blocked_source_references(
                                                governance,
                                                tuple(
                                                    ref for _, refs, _ in candidates for ref in refs
                                                ),
                                            )
                                        except (aiosqlite.Error, OSError) as exc:
                                            raise ArchiveGovernanceUnavailable(
                                                "Archive governance is unavailable"
                                            ) from exc
                                        active = {}
                                        if scan and scan.active_states and candidates and candidate_layer == "l1":
                                            active = await scan.active_states([item.record_id for item, _, _ in candidates])
                                        approved = []
                                        for item, references, lexical in candidates:
                                            if "*" in blocked or blocked.intersection(references):
                                                continue
                                            if active.get(item.record_id):
                                                continue
                                            if local and isinstance(item, ArchivedL1Evidence):
                                                approved.append(item)
                                                if match_l1_text is not None and not match_l1_text(item.content):
                                                    continue
                                            if not lexical:
                                                continue
                                            if scan and scan.observe_l1 and isinstance(item, ArchivedL1Evidence):
                                                scan.observe_l1(item)
                                            total += 1
                                            entry = (
                                                bool(scan and normalized_query and normalized_query in item.content.casefold()),
                                                item.occurred_at,
                                                item.layer,
                                                item.record_id,
                                                item,
                                            )
                                            if len(retained) < offset + limit:
                                                heapq.heappush(retained, entry)
                                            elif entry[:4] > retained[0][:4]:
                                                heapq.heapreplace(retained, entry)
                                        if ranker and approved:
                                            missing = await ranker.add(approved, encode=False)
                                            if checkpoint:
                                                overflow |= bool(missing)
                                            else:
                                                local_rows.extend(missing)
                                        if local and not checkpoint and len(local_rows) == _LOCAL_WINDOW:
                                            checkpoint = Position(index, candidate_layer, last_row)
                                        if scan and meter.exhausted():
                                            stop = Position(index, candidate_layer, last_row)
                                            break
                                        # A dated continuation exists only after a complete lexical
                                        # miss against this catalogue. Avoid rereading the entire
                                        # remaining range for each native batch.
                                        if overflow and checkpoint and not bounded and scan and scan.cursor and not total:
                                            stop = checkpoint
                                            break
                                if remaining_rows == 0 and last_row is not None:
                                    async with archive.execute(
                                        f"SELECT 1 FROM {table} WHERE rowid < ? LIMIT 1", (last_row,),
                                    ) as more:
                                        if await more.fetchone():
                                            stop = Position(index, candidate_layer, last_row)
                                            break
                    except (aiosqlite.Error, OSError):
                        issues["archive_unreadable"] += 1
                        if scan is not None or accept_l1 is not None:
                            # Unread rows could mask revisions in an older batch.
                            break
                await governance.rollback()
        except ArchiveGovernanceUnavailable:
            raise
        except (aiosqlite.Error, OSError) as exc:
            raise ArchiveGovernanceUnavailable("Archive governance is unavailable") from exc
        ordered = sorted(retained, key=lambda row: row[:4], reverse=True)
        items = [row[4] for row in ordered[offset : offset + limit]]
        if not issues and ranker is not None and scan is not None:
            # Rebuilding absent projections is the expensive fallback. It can
            # consume a continuation, while indexed matches need no inference.
            matches, scan.semantic_incomplete = await ranker.finish(local_rows)
            if overflow and checkpoint:
                stop = checkpoint
            existing = {item.record_id for item in items}
            extra = [item for item in matches if item.record_id not in existing][:limit-len(items)]
            scan.semantic_ids = {item.record_id for item in extra}
            total += len(extra)
            items.extend(extra)
        if scan is not None and signature and await self.history_revision() != signature:
            raise ArchiveCursorExpired
        if scan is not None:
            scan.errors += sum(issues.values())
            if stop is not None:
                revisions.cursors.suspend(scan, signature, stop)
        return ArchiveSearchResult(
            items=items,
            total=total,
            limit=limit,
            offset=offset,
            partial=bool(issues or stop or (scan and scan.semantic_incomplete)),
            issues=[
                ArchiveSearchIssue(code=code, count=count) for code, count in sorted(issues.items())
            ],
        )


def _record(
    layer: str, row: sqlite3.Row, key: str, *, for_recall: bool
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
        payload = with_source_details(payload)
        references = history_references(payload)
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
    summary_references = tuple(dict.fromkeys(event_ids + [str(link["event_id"]) for link in links]))
    if not summary_references:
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
        evidence_event_ids=list(summary_references),
    )
    if item.period_end is None or item.period_end < item.occurred_at:
        raise ValueError("Archive summary period is invalid")
    return item, summary_references


_TOKEN_RE = re.compile(r"[a-z0-9_]+|[\u4e00-\u9fff]+", re.IGNORECASE)


def _query_tokens(normalized_query: str) -> tuple[str, ...]:
    if not normalized_query:
        return ()
    tokens: list[str] = []
    for match in _TOKEN_RE.findall(normalized_query):
        if re.fullmatch(r"[\u4e00-\u9fff]+", match) and len(match) > 2:
            try:
                import jieba  # type: ignore[import-untyped]  # The optional tokenizer ships no type stubs.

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
