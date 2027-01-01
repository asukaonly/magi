"""Bounded serialization of validated shared post-turn analysis."""

from dataclasses import asdict, replace
import json
from typing import Any

from magi.memory.chat_turn_links import ChatTurnLink
from magi.memory.l0.attention_update_scheduler import AttentionBatch
from .interaction_batch_analyzer import BatchInteractionAnalysis, parse_interaction_batch


def encode_interaction_analysis(
    analysis: BatchInteractionAnalysis, *, snapshot: dict[str, Any], milestone_conditions: dict[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "milestone_conditions": milestone_conditions,
        "attention_revision": int(snapshot.get("revision") or 0),
        "attention_base": list(snapshot.get("items") or []),
        "chat_links": [asdict(link) for link in analysis.chat_links],
        "analysis": {
            "turns": [
                {"turn_id": key, "sentiment": value.sentiment, "engagement": value.engagement.value,
                 "complexity": value.complexity, "outcome": value.outcome_str,
                 "satisfaction": value.satisfaction.value, "trigger_type": value.trigger_type,
                 "milestone_keys": value.milestone_keys,
                 "session_state_shift": (
                     asdict(value.session_state_shift) if value.session_state_shift is not None else None
                 ),
                 "memory_observations": [asdict(item) for item in value.memory_observations]}
                for key, value in analysis.turn_analyses.items()
            ],
            "attention_actions": [asdict(action) for action in analysis.attention_actions],
        },
    }


def decode_interaction_analysis(payload: dict[str, Any], *, batch: AttentionBatch) -> BatchInteractionAnalysis:
    raw = payload.get("analysis")
    base = payload.get("attention_base")
    if not isinstance(raw, dict) or not isinstance(base, list):
        raise ValueError("Stored post-turn analysis has an invalid shape")
    rows = raw.get("turns")
    if not isinstance(rows, list) or {row.get("turn_id") for row in rows if isinstance(row, dict)} != {turn.turn_id for turn in batch}:
        raise ValueError("Stored post-turn analysis does not match its frozen batch")
    conditions = payload.get("milestone_conditions")
    if conditions is not None and (
        not isinstance(conditions, dict)
        or not all(isinstance(k, str) and k and isinstance(v, str) and v.strip() for k, v in conditions.items())
    ):
        raise ValueError("Invalid frozen milestone conditions")
    result = parse_interaction_batch(
        json.dumps(raw), batch=batch, current_attention=base, milestone_conditions=conditions,
    )
    if result is None:
        raise ValueError("Stored post-turn analysis could not be decoded")
    links = payload.get("chat_links", [])
    if not isinstance(links, list) or len(links) > len(batch):
        raise ValueError("Invalid frozen chat link collection")
    validated = []
    for link in links:
        if (
            not isinstance(link, dict)
            or not all(isinstance(link.get(key), str) and link[key] for key in ("source_turn_id", "target_turn_id"))
            or link.get("relation") not in ("answers", "continues", "resumes")
        ):
            raise ValueError("Invalid frozen chat link")
        validated.append(ChatTurnLink(link["source_turn_id"], link["target_turn_id"], link["relation"]))
    return replace(result, chat_links=tuple(validated))
