"""Count only the named observation field the request actually selected."""

from __future__ import annotations

import unicodedata
from collections import Counter
from datetime import datetime
from typing import Any

from magi_plugin_sdk.storage_models.source_facets import SourceFacet, declared_source_facets, normalize_facet_text

from ..archives.ports import ArchiveSearchRepository
from ..fact_literals import literal_span
from ..hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from ..hybrid_retrieval.recall_shape import RecallShape
from .facets import facet_coverage, read_facets
from .governance import EventIdBlocklist

_FIELDS = {
    ("photo", "location"): ("photo.primary_location", "photo.location_name", "photo.location_alias"),
    ("browser", "domain"): ("browser.domain",),
    ("music", "track"): ("music.track", "music.track_alias"),
    ("music", "artist"): ("music.artist",),
    ("music", "album"): ("music.album",),
}
_METRICS = {
    "photo": ("photo.count", "photos"),
    "browser": ("browser.visit_count", "visits"),
    "music": ("music.play_count", "plays"),
}


def _identity(value: str) -> str:
    # Index text drops punctuation. A-b.com and a.b.com must remain distinct.
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _number(facets: list[SourceFacet], name: str) -> float | None:
    values = {f.numeric_value for f in facets if f.facet_name == name}
    if len(values) != 1:
        return None
    value = values.pop()
    return value if value is not None and value >= 0 else None


async def expand_structured_recall(
    *,
    l1_store: Any,
    request: RetrievalQuery,
    recall_shape: RecallShape,
    payload: RetrievalPayload,
    event_id_blocklist: EventIdBlocklist | None = None,
    archives: ArchiveSearchRepository | None = None,
) -> dict[str, Any] | None:
    """Use the index for candidates and the source declarations for identity and totals."""
    domain, target = recall_shape.domain_hint, recall_shape.filter
    if (
        not target or recall_shape.desired_coverage != "exhaustive"
        or recall_shape.freshness != "retained" or recall_shape.time_basis != "recorded"
        or recall_shape.provider_hint or recall_shape.account_hint
        or literal_span(request.query, target.value, "text") is None
    ):
        return None
    names = _FIELDS.get((domain, target.by))
    if not names:
        return None
    identity = _identity(target.value)
    identities = {identity, identity.removeprefix("www.")} if domain == "browser" else {identity}
    keys = {normalize_facet_text(value) for value in identities}
    if "" in keys:
        return None

    events, incomplete = await read_facets(
        l1_store, request=request, names=list(names), aliases=keys,
        archives=archives, trace=payload.trace, event_id_blocklist=event_id_blocklist,
    )
    field, label = _METRICS[domain]
    metric = "photo_count" if domain == "photo" else "metric_value"
    items: list[dict[str, Any]] = []
    for event in events:
        facets = declared_source_facets(event)
        if not any(f.facet_name in names and f.text_value and _identity(f.text_value) in identities for f in facets):
            continue
        value = _number(facets, field)
        item: dict[str, Any] = {
            "event_id": event["event_id"], "timestamp": event["timestamp"], "source": event["source"],
            "content": str(event.get("content") or ""),
            metric: int(value) if value is not None and value.is_integer() else None,
        }
        if event.get("archived"):
            item["archived"] = True
        if domain == "music":
            item["duration_sec"] = _number(facets, "music.play_duration_sec")
        items.append(item)
    if not items:
        return None

    returned = items[:max(request.limit, 20)]
    coverage = facet_coverage(
        items, returned=len(returned), incomplete=incomplete, metric=metric,
        scope={"facet_names": list(names), "by": target.by, "value": target.value},
    )
    total_key = "photo_count" if domain == "photo" else "metric_total"
    summary: dict[str, Any] = {"scope_label": f"{target.by}: {target.value}", "metric_label": label, total_key: None}
    if not incomplete:
        years = Counter(datetime.fromtimestamp(i["timestamp"]).year for i in items if i["timestamp"] > 0)
        summary["session_count" if domain == "photo" else "event_count"] = len(items)
        summary.update(
            first_timestamp=items[0]["timestamp"], last_timestamp=items[-1]["timestamp"],
            by_year=dict(sorted(years.items())),
        )
        if coverage["can_claim_total"]:
            summary[total_key] = sum(i[metric] for i in items)
        if domain == "music" and all(i["duration_sec"] is not None for i in items):
            summary["duration_total_sec"] = sum(i["duration_sec"] for i in items)
    return {
        "domain": domain, "operation": recall_shape.operation, "title": f"{domain.title()} structured recall",
        "coverage": coverage, "summary": summary, "items": returned,
    }
