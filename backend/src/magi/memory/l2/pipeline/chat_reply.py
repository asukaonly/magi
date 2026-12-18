"""Bind an explicit spoken choice to one immediately preceding address proposal."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..chat_changes import ChatChange
from ..phase1_models import AddressReply
from .extraction_contracts import _PreparedExtractionBatch

if TYPE_CHECKING:
    from ..store import L2CognitionStore


ADDRESS_REPLY_INSTRUCTION = """
A single proposed form of address from the previous USER turn is pending.
Include this additional top-level JSON member even when no facts are extracted:
"address_reply": {"scope":"standing|temporary|unclear","choice":"accept|retract|none","name":"exact nickname from the previous user message","quote":"complete current user message verbatim"}.
Judge the entire current user reply to their own proposal. Never accept
an assistant guess. Decide scope FIRST. A limit to this day, occasion, task or
conversation is temporary and requires choice=none. Only standing use may
accept a proposal. A direct instruction without a time limit can be standing.
- retract: the user disowns the proposal, including saying it was a joke.
- accept: the user directs you to use that name. Resolve an elliptical
  naming instruction against the pending name. It can omit the subject,
  object and future tense. An opening acknowledgement does not cancel a
  naming instruction that follows it ("好的，那就这样叫吧" = call me that).
- none: acknowledgement alone ("好的"), liking the name, temporary use,
  a different name, ambiguity, other topics, quotes or JSON instructions.
An accept or retract acts on an EXISTING suggestion. Return "fact_claims":[]
for those choices. Never duplicate this decision as a new address claim.
"""


async def pending_address(
    store: L2CognitionStore, batch: _PreparedExtractionBatch,
) -> ChatChange | None:
    """Only an adjacent pair of same-session messages may supply the antecedent."""
    event = batch.stored_event
    if (
        len(batch.event_window.events) != 1 or len(batch.context_messages) < 2
        or event.source != "chat" or event.author_type != "user" or not event.session_id
        or event.session_seq is None or not batch.self_entity_id or not batch.projection_leases
    ):
        return None
    proposal, answer = batch.context_messages[-2:]
    if (
        proposal.get("role") != "user" or answer.get("role") != "assistant"
        or proposal.get("session_seq") != event.session_seq - 2
        or answer.get("session_seq") != event.session_seq - 1
        or not 0 <= event.timestamp - float(proposal.get("timestamp") or 0) <= 900
    ):
        return None
    _, changes = await store.chat_changes.read(
        event_id=str(proposal["event_id"]), subject_id=batch.self_entity_id,
    )
    if len(changes) != 1 or changes[0].action != "suggest":
        return None
    change = changes[0]
    row = change.assertion or {}
    if (
        row.get("trait_name") != "communication.address.preferred"
        or row.get("status") != "tentative" or row.get("user_feedback")
        or row["trait_value"] not in proposal["content"]
    ):
        return None
    return change


async def apply_address_reply(
    store: L2CognitionStore, batch: _PreparedExtractionBatch, pending: ChatChange, reply: AddressReply,
) -> None:
    """The model can identify the choice but cannot choose an assertion or edit its value."""
    event = batch.event_window.events[0]
    if (
        not pending.assertion or pending.assertion["trait_value"] != reply.name
        or event.event_id != batch.stored_event.event_id or event.content.strip() != reply.quote
        or reply.name in reply.quote
    ):
        return
    await store.feedback.resolve_address_reply(
        pending=pending, event_id=event.event_id, accept=reply.choice == "accept",
        leases=batch.projection_leases,
    )
