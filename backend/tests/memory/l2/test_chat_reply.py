"""A spoken response can only resolve one exact pending suggestion."""

from types import SimpleNamespace

import pytest

from magi.memory.l2.phase1_models import AddressReply
from magi.memory.l2.pipeline.chat_reply import apply_address_reply, pending_address
from magi.memory.l2.projection.errors import ProjectionAttemptFencedError
from memory.l2.test_chat_changes import prepare
from memory.l2.test_chat_directives import _candidate
from memory.l2.test_entity_projection_fencing import _running_lease, _stale


async def _batch(store):
    await prepare(store)
    await store.upsert_assertion_candidate(_candidate("suggest", "e", "Aya"))
    event = SimpleNamespace(
        session_id="s", session_seq=2, event_id="answer", content="that's what I meant",
        timestamp=110, author_type="user", source="chat",
    )
    return SimpleNamespace(
        stored_event=event, event_window=SimpleNamespace(events=[event]),
        self_entity_id="user:local_user", projection_leases=[await _running_lease(store, "answer")],
        context_messages=[
            {"role": "user", "session_seq": 0, "timestamp": 100, "event_id": "e", "content": "Call me Aya?"},
            {"role": "assistant", "session_seq": 1, "timestamp": 104, "content": "Aya?"},
        ],
    )


@pytest.mark.parametrize("choice,status", [("accept", "stable"), ("retract", "archived")])
async def test_spoken_choice_requires_single_current_proposal_and_complete_quote(l2_store_with_schema, choice, status):
    store = l2_store_with_schema
    batch = await _batch(store)
    proposal = await pending_address(store, batch)
    assert proposal
    assertion_id = proposal.assertion["assertion_id"]
    await apply_address_reply(store, batch, proposal, AddressReply(choice, "Aya", "that's"))
    await apply_address_reply(store, batch, proposal, AddressReply(choice, "Mika", batch.stored_event.content))
    assert (await store.get_tom_assertion(assertion_id=assertion_id))["status"] == "tentative"
    reply = AddressReply.parse({"choice": choice, "scope": "standing", "name": "Aya", "quote": batch.stored_event.content})
    assert reply is not None
    await apply_address_reply(store, batch, proposal, reply)
    assert (await store.get_tom_assertion(assertion_id=assertion_id))["status"] == status
    assert await pending_address(store, batch) is None


async def test_new_turn_or_dismissal_during_projection_makes_reply_ineligible(l2_store_with_schema):
    store = l2_store_with_schema
    batch = await _batch(store)
    proposal = await pending_address(store, batch)
    assert proposal
    batch.stored_event.session_seq = 5
    assert await pending_address(store, batch) is None
    batch.stored_event.session_seq = 2
    reply = AddressReply("accept", "Aya", batch.stored_event.content)
    lease, = batch.projection_leases
    batch.projection_leases = [_stale(lease)]
    with pytest.raises(ProjectionAttemptFencedError):
        await apply_address_reply(store, batch, proposal, reply)
    batch.projection_leases = [lease]
    await store.chat_changes.dismiss(proposal)
    await apply_address_reply(store, batch, proposal, reply)
    assert not await pending_address(store, batch)
    assert (await store.get_tom_assertion(assertion_id=proposal.assertion["assertion_id"]))["status"] == "tentative"


@pytest.mark.parametrize("payload", [None, {}, {"choice": "accept"}, {"choice": "yes", "name": "Aya", "quote": "ok"}])
def test_invalid_choice_is_not_a_decision(payload):
    assert AddressReply.parse(payload) is None


@pytest.mark.parametrize("scope", [None, "temporary", "unclear", "sometimes"])
def test_limited_or_unknown_address_scope_cannot_confirm_a_proposal(scope):
    data = {"choice": "accept", "name": "小雨", "quote": "就今天这么叫。"}
    if scope is not None:
        data["scope"] = scope
    assert AddressReply.parse(data) is None
