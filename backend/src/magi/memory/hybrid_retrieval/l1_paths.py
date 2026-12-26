"""L1 retrieval search path implementations."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from ...utils.diagnostic_logging import full_content_logging_enabled
from ..evidence.policy import is_profile_audit_source
from .answerability import extract_query_tokens, extract_quoted_spans
from .debug_detail import DETAIL_LIMIT, event_record, log_detail
from ..event_retrieval import EventSearchScope, LexicalWindowIncomplete, record_lexical_gap, record_vector_gap
from .models import L1Conditions, TimeRange
from .protocols import L1StoreProtocol
from .retained_scope import RetainedSourceScope

logger = logging.getLogger(__name__)


def search_scope(
    conditions: L1Conditions,
    time_range: TimeRange | None,
    session_id: str | None,
    user_id: str | None,
    l1_retrieval_scopes: list[str] | None,
) -> EventSearchScope:
    """Use the same event selection before fusion and when releasing originals."""
    return EventSearchScope(
        session_id=session_id, user_id=user_id, event_types=conditions.event_types or None,
        source_filters=conditions.source_filters or None, domain_filters=conditions.domain_filters or None,
        exclude_domain=_runtime_telemetry_exclusion(conditions),
        time_start=time_range.start if time_range else None, time_end=time_range.event_end if time_range else None,
        l1_retrieval_scopes=l1_retrieval_scopes,
    )


class L1SearchPathMixin:
    """Run the BM25, vector, keyword, and temporal L1 search paths."""

    _store: L1StoreProtocol
    _retained_scope: RetainedSourceScope | None

    def _allows_original(self, row: dict[str, Any]) -> bool:
        # Enforce source ownership before ranking, even for old fact-authoritative patches.
        return not is_profile_audit_source(row.get("source")) and (
            self._retained_scope is None or self._retained_scope.allows(row)
        )

    async def _bm25_path(self, query: str, limit: int, *, scope: EventSearchScope) -> list[str]:
        ids, self._last_bm25_path_details = await self._bm25_path_with_details(query, limit, scope, strict=False)
        return ids

    async def _temporal_bm25_path(self, query: str, limit: int, *, scope: EventSearchScope) -> list[str]:
        ids, self._last_temporal_bm25_path_details = await self._bm25_path_with_details(
            query, limit, scope, strict=True,
        )
        return ids

    async def _bm25_path_with_details(
        self, query: str, limit: int, scope: EventSearchScope, *, strict: bool,
    ) -> tuple[list[str], dict[str, dict[str, Any]]]:
        """Constrain lexical ranking to the requested dates, then refill after authorization."""
        try:
            accepted = await self._store.bm25_search(
                query, limit=limit, strict=strict, scope=scope,
                authorize=lambda ids: self._eligible_ids(ids, scope),
            )
        except LexicalWindowIncomplete as exc:
            record_lexical_gap(exc.reason)
            accepted = exc.hits
        except Exception as exc:
            record_lexical_gap("lexical_read_failed")
            logger.warning("BM25 path failed: %s", type(exc).__name__)
            return [], {}
        return [key for key, _ in accepted], {
            key: {"rank": rank, "score": score} for rank, (key, score) in enumerate(accepted, 1)
        }

    async def _eligible_ids(self, ids: list[str], scope: EventSearchScope) -> set[str]:
        accepted: set[str] = set()
        for start in range(0, len(ids), 500):
            rows = await self._store.fetch_events(ids[start:start + 500], **scope)
            accepted.update(row["event_id"] for row in rows if self._allows_original(row))
        return accepted

    async def _vector_path_with_details(
        self, query: str, limit: int, *, scope: EventSearchScope,
    ) -> tuple[list[str], dict[str, dict[str, Any]]]:
        """Spend the search budget on distinct originals in the requested scope."""
        try:
            hits = await self._store.scoped_vector_search(
                query=query, limit=limit, scope=scope,
                allows=self._allows_original if self._retained_scope is not None else None,
            )
            details: dict[str, dict[str, Any]] = {}
            for rank, hit in enumerate(hits, 1):
                event_id = hit.entity_id.rsplit("::chunk-", 1)[0]
                details[event_id] = {
                    "rank": rank,
                    "best_distance": hit.distance,
                    "best_chunk_id": hit.entity_id,
                    "best_chunk_rank": rank,
                    "chunk_hits": [{"chunk_rank": rank, "chunk_id": hit.entity_id, "distance": hit.distance}],
                }
            return list(details), details
        except Exception as exc:
            record_vector_gap("vector_read_failed")
            logger.warning("Vector path failed: %s", type(exc).__name__)
            return [], {}

    async def _keyword_path(
        self, conditions: L1Conditions, limit: int, *, scope: EventSearchScope,
    ) -> list[str]:
        """Read matching pages until the visible keyword window is full."""
        try:
            events: list[dict[str, Any]] = []
            offset = 0
            event_types = scope["event_types"] or []
            while len(events) < limit:
                page = await self._store.query_events(
                    session_id=scope["session_id"], user_id=scope["user_id"],
                    event_type=event_types[0] if len(event_types) == 1 else None,
                    source_filters=scope["source_filters"], query=conditions.content_query or None,
                    start_time=scope["time_start"], end_time=scope["time_end"],
                    exclude_memory_domain=scope["exclude_domain"], l1_retrieval_scopes=scope["l1_retrieval_scopes"],
                    limit=limit, offset=offset,
                )
                offset += len(page)
                events.extend(
                    row for row in page
                    if (not event_types or row["event_type"] in event_types)
                    and (not scope["domain_filters"] or row["memory_domain"] in scope["domain_filters"])
                    and self._allows_original(row)
                )
                if len(page) < limit:
                    break
            events = events[:limit]
            quoted_phrases = extract_quoted_spans(conditions.content_query)
            if quoted_phrases:
                matched_scored: list[tuple[int, str]] = []
                for event in events:
                    normalized_content = " ".join(extract_query_tokens(event.get("content", "")))
                    quote_hits = sum(
                        1 for phrase in quoted_phrases if phrase and phrase in normalized_content
                    )
                    if quote_hits > 0:
                        matched_scored.append((quote_hits, str(event.get("event_id") or "")))
                matched_scored.sort(key=lambda item: item[0], reverse=True)
                return [event_id for _, event_id in matched_scored if event_id]

            query_tokens = [token for token in conditions.content_query.lower().split() if token]
            matched = [
                event["event_id"]
                for event in events
                if all(token in event.get("content", "").lower() for token in query_tokens)
            ]
            return matched
        except Exception as exc:
            record_lexical_gap("keyword_read_failed")
            logger.warning("Keyword path failed: %s", type(exc).__name__)
            return []

    async def _filter_ids_by_user(self, event_ids: List[str], user_id: str) -> List[str]:
        """Return the subset of *event_ids* that belong to *user_id*."""
        return await self._store.filter_ids_by_user(event_ids, user_id)

    async def _filter_ids_by_l1_retrieval_scope(
        self,
        event_ids: List[str],
        scopes: Optional[List[str]],
        *,
        user_id: Optional[str] = None,
    ) -> List[str]:
        """Return event IDs whose persisted L1 evidence scope is allowed."""
        if scopes is None:
            return event_ids
        if not scopes or not event_ids:
            return []
        events = await self._store.fetch_events(
            event_ids,
            user_id=user_id,
            l1_retrieval_scopes=scopes,
        )
        allowed = {str(event.get("event_id") or "") for event in events}
        return [event_id for event_id in event_ids if event_id in allowed]

    async def _fetch_and_filter(
        self,
        *,
        event_ids: List[str],
        conditions: L1Conditions,
        time_range: Optional[TimeRange],
        session_id: Optional[str],
        user_id: Optional[str],
        l1_retrieval_scopes: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Fetch full event dicts for given IDs and apply post-filters."""
        if not event_ids:
            return []

        results = await self._fetch_l1_filtered_events(
            event_ids=event_ids,
            conditions=conditions,
            time_range=time_range,
            session_id=session_id,
            user_id=user_id,
            l1_retrieval_scopes=l1_retrieval_scopes,
        )
        result_ids = [str(item.get("event_id") or "") for item in results]
        dropped_ids = _dropped_event_ids(event_ids=event_ids, result_ids=result_ids)
        dropped_rows = await self._hydrate_dropped_l1_rows(
            dropped_ids=dropped_ids,
            user_id=user_id,
            l1_retrieval_scopes=l1_retrieval_scopes,
        )
        dropped_by_id = {str(row.get("event_id") or ""): row for row in dropped_rows}
        filters = _fetch_filter_trace(
            conditions=conditions,
            time_range=time_range,
            session_id=session_id,
            user_id=user_id,
            l1_retrieval_scopes=l1_retrieval_scopes,
        )
        _log_l1_fetch_filter_trace(
            conditions=conditions,
            event_ids=event_ids,
            results=results,
            result_ids=result_ids,
            dropped_ids=dropped_ids,
            dropped_by_id=dropped_by_id,
            filters=filters,
        )
        return results

    async def _fetch_l1_filtered_events(
        self,
        *,
        event_ids: List[str],
        conditions: L1Conditions,
        time_range: Optional[TimeRange],
        session_id: Optional[str],
        user_id: Optional[str],
        l1_retrieval_scopes: Optional[List[str]],
    ) -> List[Dict[str, Any]]:
        scope = search_scope(conditions, time_range, session_id, user_id, l1_retrieval_scopes)
        rows = await self._store.fetch_events(event_ids, **scope)
        return [row for row in rows if self._allows_original(row)]

    async def _hydrate_dropped_l1_rows(
        self,
        *,
        dropped_ids: List[str],
        user_id: Optional[str],
        l1_retrieval_scopes: Optional[List[str]],
    ) -> List[Dict[str, Any]]:
        if not dropped_ids:
            return []
        try:
            return await self._store.fetch_events(
                dropped_ids[:DETAIL_LIMIT],
                user_id=user_id,
                l1_retrieval_scopes=l1_retrieval_scopes,
            )
        except Exception:
            logger.debug("Failed to hydrate dropped L1 rows for debug log", exc_info=True)
            return []

    async def _log_l1_path_detail(
        self,
        *,
        content_query: str,
        user_id: Optional[str],
        time_range: Optional[TimeRange],
        l1_retrieval_scopes: Optional[List[str]],
        paths: Dict[str, List[str]],
        path_details: Dict[str, Dict[str, Dict[str, Any]]],
    ) -> None:
        """Log rich L1 path candidates at INFO level for temporary diagnosis."""
        try:
            selected_ids: list[str] = []
            for ids in paths.values():
                selected_ids.extend(ids[:DETAIL_LIMIT])
            selected_ids = list(dict.fromkeys(selected_ids))
            rows = await self._store.fetch_events(
                selected_ids,
                user_id=user_id,
                l1_retrieval_scopes=l1_retrieval_scopes,
            )
            by_id = {str(row.get("event_id") or ""): row for row in rows}
            log_detail(
                logger,
                "L1 PATH DETAIL",
                {
                    "content_query": content_query,
                    "user_id": user_id,
                    "time_range": (
                        {"start": time_range.start, "end": time_range.event_end}
                        if time_range is not None
                        else None
                    ),
                    "l1_retrieval_scopes": l1_retrieval_scopes,
                    "paths": {
                        name: {
                            "total_count": len(ids),
                            "logged_count": min(len(ids), DETAIL_LIMIT),
                            "candidates": [
                                event_record(
                                    by_id.get(event_id),
                                    rank=rank,
                                    path=name,
                                    path_rank=path_details.get(name, {})
                                    .get(event_id, {})
                                    .get("rank"),
                                    path_score=(
                                        path_details.get(name, {}).get(event_id, {}).get("score")
                                        if "score" in path_details.get(name, {}).get(event_id, {})
                                        else path_details.get(name, {})
                                        .get(event_id, {})
                                        .get("best_distance")
                                    ),
                                )
                                | {
                                    "path_detail": path_details.get(name, {}).get(event_id, {}),
                                    "event_id": event_id,
                                }
                                for rank, event_id in enumerate(ids[:DETAIL_LIMIT], start=1)
                            ],
                        }
                        for name, ids in paths.items()
                    },
                },
            )
        except Exception:
            logger.warning("Failed to log L1 path detail", exc_info=True)


def _runtime_telemetry_exclusion(conditions: L1Conditions) -> str | None:
    from ..event_contracts import MemoryDomain

    if conditions.domain_filters:
        return None
    return MemoryDomain.RUNTIME_TELEMETRY.label


def _dropped_event_ids(
    *,
    event_ids: List[str],
    result_ids: List[str],
) -> List[str]:
    result_id_set = set(result_ids)
    return [event_id for event_id in event_ids if event_id not in result_id_set]


def _fetch_filter_trace(
    *,
    conditions: L1Conditions,
    time_range: Optional[TimeRange],
    session_id: Optional[str],
    user_id: Optional[str],
    l1_retrieval_scopes: Optional[List[str]],
) -> Dict[str, Any]:
    return {
        "session_id": session_id,
        "user_id": user_id,
        "event_types": conditions.event_types or None,
        "source_filters": conditions.source_filters or None,
        "domain_filters": conditions.domain_filters or None,
        "exclude_domain": _runtime_telemetry_exclusion(conditions),
        "time_range": (
            {"start": time_range.start, "end": time_range.event_end} if time_range is not None else None
        ),
        "l1_retrieval_scopes": l1_retrieval_scopes,
    }


def _log_l1_fetch_filter_trace(
    *,
    conditions: L1Conditions,
    event_ids: List[str],
    results: List[Dict[str, Any]],
    result_ids: List[str],
    dropped_ids: List[str],
    dropped_by_id: Dict[str, Dict[str, Any]],
    filters: Dict[str, Any],
) -> None:
    query_log = (
        conditions.content_query
        if full_content_logging_enabled()
        else f"[content omitted; {len(conditions.content_query)} chars]"
    )
    logger.info(
        "L1 fetch filters applied | content_query=%r input_count=%d "
        "output_count=%d dropped_count=%d dropped_ids_sample=%s "
        "result_ids_sample=%s filters=%s",
        query_log,
        len(event_ids),
        len(results),
        len(dropped_ids),
        dropped_ids[:10],
        result_ids[:10],
        filters,
    )
    log_detail(
        logger,
        "L1 FETCH FILTER DETAIL",
        {
            "content_query": conditions.content_query,
            "input_count": len(event_ids),
            "output_count": len(results),
            "dropped_count": len(dropped_ids),
            "filters": filters,
            "result_events": [
                event_record(event, rank=rank)
                for rank, event in enumerate(results[:DETAIL_LIMIT], start=1)
            ],
            "dropped_events": [
                event_record(dropped_by_id.get(event_id), rank=rank) | {"event_id": event_id}
                for rank, event_id in enumerate(dropped_ids[:DETAIL_LIMIT], start=1)
            ],
        },
    )


__all__ = ["L1SearchPathMixin"]
