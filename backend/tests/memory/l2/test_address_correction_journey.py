"""Replay synthetic provider responses through the actual L1 and L2 writers."""

from __future__ import annotations

from _shared.memory_events import projected_event
import asyncio
import hashlib
import json
from pathlib import Path

import pytest

from magi.events.events import EventTypes

from .test_llm_service import _FakeAdapter
from .test_personal_document_portrait import _memory
from .test_preference_exclusions import _read


async def _send(memory, index: int, content: str, *, assistant: bool = False):
    before = memory.get_l2_pipeline_stats()["extract_completed"]
    receipt = await memory.ingest_event(projected_event(
        event_type=EventTypes.AI_RESPONSE if assistant else EventTypes.USER_MESSAGE, source='chat',
        author_type="assistant" if assistant else "user", content=content, user_id='local_user',
        session_id='address', turn_id=f'turn-{index // 2}', idempotency_key=f'msg-{index}',
        event_id=f'address-{index}', timestamp=1797560501.0 + index * 4,
    ))
    if assistant:
        assert not receipt["l2_job_enqueued"]
        return
    assert receipt["l2_job_enqueued"]
    for _ in range(500):
        stats = memory.get_l2_pipeline_stats()
        assert not stats["extract_failed"], stats
        if stats["extract_completed"] == before + 1:
            return
        await asyncio.sleep(0.02)
    pytest.fail("L2 projection did not complete")


@pytest.mark.parametrize("invalid_reference", [False, True])
async def test_address_update_needs_the_exact_authored_sentence(tmp_path, invalid_reference):
    # One real correction also proposed a prohibition. The reviewer rejected it.
    turns = json.loads((Path(__file__).parent / "fixtures/address_correction.json").read_text())
    initial, correction = turns
    if invalid_reference:
        for claim in correction["extraction"]["fact_claims"]:
            claim["evidence_ref"] = "C1.S1"
    adapter = _FakeAdapter(
        [json.dumps(turn["extraction"]) for turn in turns],
        review_responses=[json.dumps(turn["review"]) for turn in turns],
    )
    memory = await _memory(tmp_path, adapter)
    try:
        await _send(memory, 0, initial["message"])
        await _send(memory, 1, "好呀，小舟。", assistant=True)
        await _send(memory, 2, correction["message"])
        assert len(adapter.calls) == 2
        assert len(adapter.review_calls) == (1 if invalid_reference else 2)
        rows = await _read(memory, """
            SELECT trait_name, trait_value, status, user_feedback
            FROM tom_trait_assertions ORDER BY valid_from
        """)
        assert all(r["trait_name"] == "communication.address.preferred" for r in rows)
        assert [(r["trait_value"], r["status"], r["user_feedback"]) for r in rows] == (
            [("小舟", "stable", "confirmed")] if invalid_reference else
            [("小舟", "superseded", "confirmed"), ("小周", "stable", "confirmed")]
        )
        changes = await _read(memory, "SELECT action FROM l2_chat_changes WHERE event_id='address-2'")
        evidence = await _read(memory, """
            SELECT author_type, evidence_locator_json FROM l2_claim_evidence
            WHERE event_id='address-2' AND link_role='supporting'
        """)
        if invalid_reference:
            assert not changes and not evidence
            return
        assert changes == [{"action": "correct"}]
        row, = evidence
        assert row["author_type"] == "user"
        locator = json.loads(row["evidence_locator_json"])
        message = correction["message"]
        assert (locator["start"], locator["end"]) == (0, len(message))
        assert locator["quote_hash"] == locator["content_hash"] == hashlib.sha256(message.encode()).hexdigest()
    finally:
        await memory.shutdown()
