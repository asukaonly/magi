"""Apply host-bound chat choices at the governed assertion write boundary."""

from __future__ import annotations

from typing import Any

import aiosqlite

from ..assertion_values import decode_assertion_literal
from ..phase1_models import ChatInstruction
from ..profile_protection import is_private_trait

_ADDRESS = "communication.address.preferred"
_FORBIDDEN = "communication.address.disallowed"
_STYLE = "communication.response_style.preferred"


def has_chat_choice_provenance(row: aiosqlite.Row | dict[str, Any]) -> bool:
    """Identify a chat-applied choice, including after its last source is withdrawn."""
    return row["source_domain"] == "user_authored" and row["inference_depth"] == "explicit"


def governed_instruction(candidate: dict[str, Any]) -> ChatInstruction | None:
    """Recheck scope and source after withdrawal and lifecycle filtering."""
    instruction = candidate.get("chat_instruction")
    if (
        not isinstance(instruction, ChatInstruction)
        or instruction.event_id not in candidate["evidence_events"]
        or candidate["source_domain"] != "user_authored"
        or candidate["inference_depth"] != "direct"
        or candidate["entity_type"] != "user"
        or candidate["scope_key"] != "global"
        or candidate["temporal_scope"] not in {"stable", "persistent"}
        or candidate.get("valid_to") is not None
        or candidate.get("expires_at") is not None
        or not candidate["trait_value"]
    ):
        return None
    trait = candidate["trait_name"]
    if is_private_trait(trait):
        return ChatInstruction("suggest", instruction.event_id, instruction.occurred_at)
    if trait == _FORBIDDEN:
        return instruction if instruction.action == "stop" else None
    if trait in {_ADDRESS, _STYLE} and instruction.action in {
        "set",
        "suggest",
        "change",
        "correct",
        "remember",
    }:
        return instruction
    if trait == "preference.affinity" and instruction.action in {"change", "correct", "remember"}:
        return instruction
    return None


async def can_apply_instruction(
    db: aiosqlite.Connection,
    instruction: ChatInstruction,
    candidate: dict[str, Any],
    existing: aiosqlite.Row | None,
) -> bool:
    """Never let stale, tentative or conflicting evidence unseat a current decision."""
    if instruction.action == "suggest":
        return False
    if existing:
        if existing["authority_ref"]:
            return False
        current_value = existing["trait_value"]
        if existing["user_feedback"] == "confirmed":
            if instruction.action == "remember" or candidate["trait_value"] == current_value:
                return False
            # A prohibition names one form, never a replacement for the whole list.
            if instruction.action == "stop" and decode_assertion_literal(_FORBIDDEN, current_value):
                return False
        if instruction.occurred_at < max(
            float(existing["valid_from"] or 0),
            float(existing["user_feedback_at"] or 0),
        ):
            return False
    if candidate["trait_name"] != _ADDRESS:
        return True
    async with db.execute(
        """SELECT trait_value FROM tom_trait_assertions
           WHERE entity_id = ? AND trait_name = ? AND scope_key = 'global'
             AND status = 'stable' AND valid_to IS NULL""",
        (candidate["entity_id"], _FORBIDDEN),
    ) as cursor:
        for row in await cursor.fetchall():
            values = decode_assertion_literal(_FORBIDDEN, row["trait_value"])
            if candidate["trait_value"] in (values if isinstance(values, list) else [values]):
                return False
    return True


async def retire_forbidden_address(
    db: aiosqlite.Connection,
    candidate: dict[str, Any],
    instruction: ChatInstruction,
    now: float,
) -> str | None:
    """Stop using the specific name, without treating the prohibition as a replacement."""
    async with db.execute(
        """UPDATE tom_trait_assertions
           SET status = 'superseded', valid_to = ?, superseded_at = ?, updated_at = ?
           WHERE entity_id = ? AND trait_name = ? AND trait_value = ?
             AND scope_key = 'global' AND valid_to IS NULL
             AND status IN ('stable','corroborated','tentative')
             AND COALESCE(valid_from, 0) <= ? AND COALESCE(user_feedback_at, 0) <= ?
           RETURNING assertion_id""",
        (
            instruction.occurred_at,
            now,
            now,
            candidate["entity_id"],
            _ADDRESS,
            candidate["trait_value"],
            instruction.occurred_at,
            instruction.occurred_at,
        ),
    ) as cursor:
        retired = await cursor.fetchone()
    return str(retired["assertion_id"]) if retired else None
