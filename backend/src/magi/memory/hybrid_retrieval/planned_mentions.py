"""Bounded discovery of user statements dated for a different day than their recording."""

from __future__ import annotations

from datetime import date
import math
import re
from typing import Any

from magi.events.events import EventTypes

from ..evidence.policy import FACT_CANDIDATE_SCOPES
from ..evidence.recall import CONVERSATION_SOURCES, is_conversation_only
from .explicit_intent import unquoted_text
from .models import IntentDecision, RetrievalQuery
from .protocols import L1StoreProtocol
from .retained_scope import current_retained_scope

_LOOKBACK_SECONDS = 90 * 86400
_RECORD_LIMIT = 100
_REVIEW_LIMIT = 16
_MONTHS = "January February March April May June July August September October November December".split()


def _literal_day(day: date) -> re.Pattern[str]:
    """Require a complete explicit date. A yearless or relative mention needs a resolved Claim."""
    month = f"0?{day.month}" if day.month < 10 else str(day.month)
    number = f"0?{day.day}" if day.day < 10 else str(day.day)
    return re.compile(
        rf"(?<!\d)(?:{day.year}\s*年\s*{month}\s*月\s*{number}\s*[日号]"
        rf"|{day.year}(?P<sep>[/-]){month}(?P=sep){number}(?!\d)"
        rf"|\b{_MONTHS[day.month - 1]}\s+{number}(?:st|nd|rd|th)?,?\s+{day.year}\b)",
        re.IGNORECASE,
    )


async def prior_dated_statements(
    store: L1StoreProtocol, request: RetrievalQuery, decision: IntentDecision,
) -> list[dict[str, Any]]:
    """Find prior candidates only. Date overlap alone cannot prove that a plan exists."""
    shape, window = decision.recall_shape, decision.time_range
    if (
        not decision.planned_day or not window or window.start is None
        or shape.time_basis != "planned_for" or shape.freshness != "retained"
        or shape.operation not in {"enumerate", "search", "existence"}
        or shape.domain_hint not in {"unknown", "calendar"} or shape.required_fields != ("content",)
        or shape.account_hint or shape.provider_hint or current_retained_scope() is not None
        or not request.user_id or request.time_range or request.archive_cursor or request.include_conversation
    ):
        return []
    sources = CONVERSATION_SOURCES.intersection(request.source_filters or CONVERSATION_SOURCES)
    if not sources:
        return []
    day = date.fromisoformat(decision.planned_day)
    matches = _literal_day(day)
    # A separate, recent chat window leaves the original event, vector and source ranges intact.
    rows = await store.query_events(
        user_id=request.user_id, session_id=request.session_id, event_type=EventTypes.USER_MESSAGE,
        source_filters=sorted(sources), l1_retrieval_scopes=list(FACT_CANDIDATE_SCOPES),
        start_time=window.start - _LOOKBACK_SECONDS, end_time=math.nextafter(window.start, -math.inf),
        query=str(day.year), limit=_RECORD_LIMIT,
    )
    candidates = []
    for row in rows:
        content = str(row.get("content") or "")
        if (
            not row.get("event_id") or row.get("author_type") != "user" or row.get("user_id") != request.user_id
            or row.get("source") not in sources or is_conversation_only(row)
            or (request.domain_filters and row.get("memory_domain") not in request.domain_filters)
            or not 0 < len(content) <= 1000 or content == request.exclude_user_text
            or not matches.search(unquoted_text(content))
        ):
            continue
        candidates.append(row)
        if len(candidates) == _REVIEW_LIMIT:
            break
    return candidates
