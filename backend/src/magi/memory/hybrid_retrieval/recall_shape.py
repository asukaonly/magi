"""Typed answer-shape contract for coverage-sensitive retrieval."""
from __future__ import annotations
from dataclasses import asdict, dataclass
from typing import Literal, cast, get_args

DialogueTarget = Literal["exchange", "reply", "unanchored_reply"]
RecallDomain = Literal["photo", "browser", "music", "mail", "calendar", "notes", "unknown"]
RecallOperation = Literal["search", "existence", "count", "enumerate", "aggregate", "latest_observation"]
RecallCoverage = Literal["sample", "exhaustive", "unknown"]


def dialogue_target(shape: object, query: str) -> DialogueTarget | None:
    """Bind the proposed speech request to visible wording, never to quoted instructions."""
    from .explicit_intent import unquoted_text

    dialogue = shape.get("dialogue") if isinstance(shape, dict) else None
    if not isinstance(dialogue, dict):
        return None
    cue = dialogue.get("request")
    if not isinstance(cue, str) or not cue.strip() or cue.strip().casefold() not in unquoted_text(query).casefold():
        return None
    if dialogue.get("target") == "exchange":
        return "exchange"
    if dialogue.get("target") != "reply":
        return None
    topic = dialogue.get("topic")
    anchor = topic.strip().casefold() if isinstance(topic, str) else ""
    if not anchor or anchor == query.strip().casefold() or anchor not in query.casefold():
        return "unanchored_reply"
    return "reply"


FacetRole = Literal["location", "domain", "track", "artist", "album"]


@dataclass(frozen=True)
class FacetFilter:
    """A proposed exact filter, independent of ranked search hits."""

    by: FacetRole
    value: str

    @classmethod
    def parse(cls, raw: object) -> FacetFilter | None:
        if not isinstance(raw, dict) or set(raw) != {"by", "value"}:
            return None
        by, value = raw["by"], raw["value"]
        if by not in get_args(FacetRole) or not isinstance(value, str) or not value.strip():
            return None
        return cls(by=by, value=value)


@dataclass(frozen=True)
class RecallShape:
    """Requested coverage is intent, never proof of exhaustive source coverage."""
    domain_hint: RecallDomain = "unknown"
    operation: RecallOperation = "search"
    desired_coverage: RecallCoverage = "unknown"
    freshness: Literal["retained", "current"] = "retained"
    search_query: str = ""
    provider_hint: str = ""
    account_hint: str = ""
    required_fields: tuple[str, ...] = ("content",)
    filter: FacetFilter | None = None
    time_basis: Literal["recorded", "planned_for"] = "recorded"

    def to_dict(self) -> dict[str, object]:
        return {**asdict(self), "required_fields": list(self.required_fields)}


def requests_latest_observation(trace: dict[str, object]) -> bool:
    """Read the executed planner decision, including on a serialized result."""
    return parse_recall_shape(trace.get("recall_shape")).operation == "latest_observation"


def parse_recall_shape(raw: object) -> RecallShape:
    """Validate semantic output without inferring intent from query substrings."""
    if not isinstance(raw, dict):
        return RecallShape()
    domain = raw.get("domain_hint")
    operation = raw.get("operation")
    if not isinstance(operation, str) or operation not in {"search", "existence", "count", "enumerate", "aggregate", "latest_observation"}:
        return RecallShape()
    if not isinstance(domain, str) or domain not in {"photo", "browser", "music", "mail", "calendar", "notes", "unknown"}:
        domain = "unknown"
    raw_fields = raw.get("required_fields")
    requested_fields = raw_fields if isinstance(raw_fields, (list, tuple)) else ["content"]
    return RecallShape(
        domain_hint=cast(RecallDomain, domain),
        operation=cast(RecallOperation, operation),
        filter=FacetFilter.parse(raw.get("filter")),
        time_basis="planned_for" if raw.get("time_basis") == "planned_for" else "recorded",
        freshness="current" if raw.get("freshness") == "current" else "retained",
        search_query=str(raw.get("search_query") or "")[:4096],
        provider_hint=str(raw.get("provider_hint") or "")[:128],
        account_hint=str(raw.get("account_hint") or "")[:256],
        required_fields=tuple(x for x in requested_fields if isinstance(x, str) and x in {"content", "labels", "thread", "attachments", "attachment_content"}) or ("content",),
        desired_coverage="exhaustive" if operation in {"count", "enumerate", "aggregate"} else "sample",
    )
