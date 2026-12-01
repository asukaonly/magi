"""Shared contracts and constants for structured L2 hints."""

from __future__ import annotations

_STRUCTURED_GRAPH_HINT_DIRECT_FACT_KINDS = {
    "public_topology",
    "interaction_evidence",
    "explicit_fact",
}
_STRUCTURED_GRAPH_HINT_DIRECT_ORIGIN_MODES = {"source_explicit", "source_structured"}
_STRUCTURED_GRAPH_HINT_FOLLOWS_PAGE_KINDS = {
    "creator_profile",
    "creator_home",
    "creator_channel",
    "subscription",
    "subscriptions",
}
