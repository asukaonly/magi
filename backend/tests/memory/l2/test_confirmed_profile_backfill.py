"""Imported observations cannot turn a past profile value into a live conflict."""
from __future__ import annotations

import asyncio
from dataclasses import replace
import json
import time

import pytest

from ..test_durable_forgetting import _event
from . import test_pipeline
from .test_claim_text_pipeline import _open_store, _response
from .test_preference_exclusions import _read


async def _address(store, adapter, monkeypatch, name, at, *, imported=None, event_id=None):
    event_id = event_id or name
    content = f"请叫我{name}"
    event = _event(event_id, timestamp=at, content=content, session_id=event_id, turn_id=event_id)
    if imported:
        event = replace(
            event, source="history_import", event_type="history_import.document",
            metadata_json={"history_import": {"timestamp_confidence": imported, "historical": True}},
        )
    review = test_pipeline.supported_review_response

    def respond(kwargs):
        if review(kwargs) is not None:
            return json.dumps({"reviews": [{
                "claim_index": 0, "verdict": "supported", "chat_action": "set",
                "directive_quote": content,
            }]})

    adapter._responses = [_response(
        event_id=event_id, object_ref=name, evidence=content, entities=[],
        predicate="PREFERRED_FORM_OF_ADDRESS", fact_kind="explicit_fact",
    )]
    before = store.get_l2_pipeline_stats()["extract_completed"]
    with monkeypatch.context() as patch:
        patch.setattr(test_pipeline, "supported_review_response", respond)
        assert (await store.ingest_event(event))["l2_job_enqueued"]
        for _ in range(500):
            stats = store.get_l2_pipeline_stats()
            if stats["extract_completed"] > before or stats["extract_failed"]:
                break
            await asyncio.sleep(0.01)
        assert stats["extract_failed"] == 0
        assert stats["extract_completed"] == before + 1


@pytest.mark.asyncio
@pytest.mark.parametrize("order", [(0, 1, 2), (2, 1, 0), (0, 2, 1)])
async def test_dated_imports_before_chat_choice_are_only_historical(tmp_path, monkeypatch, order):
    store, adapter = await _open_store(tmp_path, "{}")
    start = time.time() - 400
    events = [("Ari", "frontmatter"), ("Kim", "frontmatter"), ("Lee", None)]
    try:
        for index in order:
            name, imported = events[index]
            await _address(store, adapter, monkeypatch, name, start + 100 * index, imported=imported)
        scan = await store.l2.list_shadow_conflicts(entity_id="user:u1", entity_type="user")
        assert not scan.pairs
        rows = await _read(store, "SELECT * FROM tom_trait_assertions ORDER BY valid_from")
        assert [(r["trait_value"], r["status"], r["valid_from"], r["valid_to"]) for r in rows] == [
            ("Ari", "superseded", start, start + 100),
            ("Kim", "superseded", start + 100, start + 200),
            ("Lee", "stable", start + 200, None),
        ]
        assert [json.loads(r["evidence_events"]) for r in rows] == [["Ari"], ["Kim"], ["Lee"]]
        assert await _read(store, "SELECT event_id, action FROM l2_chat_changes") == [
            {"event_id": "Lee", "action": "set" if order[0] == 2 else "change"},
        ]
        await store.forget_source_events(["Kim"])
        current = await store.l2.list_current_assertions(entity_id="user:u1")
        assert [(r["trait_value"], r["user_feedback"]) for r in current] == [("Lee", "confirmed")]
        await store.forget_source_events(["Lee"])
        assert not await store.l2.list_current_assertions(entity_id="user:u1")
    finally:
        await store.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("offset, confidence", [(0, "frontmatter"), (10, "frontmatter"), (-100, "file_mtime")])
async def test_current_or_uncertain_imports_still_require_review(tmp_path, monkeypatch, offset, confidence):
    store, adapter = await _open_store(tmp_path, "{}")
    start = time.time() - 200
    try:
        await _address(store, adapter, monkeypatch, "Lee", start)
        await _address(store, adapter, monkeypatch, "Sam", start + offset, imported=confidence)
        scan = await store.l2.list_shadow_conflicts(entity_id="user:u1", entity_type="user")
        assert [(p.shadow["trait_value"], p.authoritative["trait_value"]) for p in scan.pairs] == [
            ("Sam", "Lee"),
        ]
    finally:
        await store.shutdown()


@pytest.mark.asyncio
async def test_late_import_does_not_split_prior_chat_choices_or_keep_them_alive(tmp_path, monkeypatch):
    store, adapter = await _open_store(tmp_path, "{}")
    start = time.time() - 500
    try:
        await _address(store, adapter, monkeypatch, "Kim", start + 100)
        await _address(store, adapter, monkeypatch, "Lee", start + 300)
        await _address(store, adapter, monkeypatch, "Sam", start + 200, imported="frontmatter")
        await _address(store, adapter, monkeypatch, "Lee", start, imported="frontmatter", event_id="old-Lee")
        rows = await _read(store, "SELECT * FROM tom_trait_assertions ORDER BY valid_from")
        assert [(json.loads(r["evidence_events"]), r["valid_from"], r["valid_to"]) for r in rows] == [
            (["old-Lee"], start, start + 100),
            (["Kim"], start + 100, start + 300),
            (["Lee"], start + 300, None),
        ]
        assert await _read(store, """
            SELECT outcome, reason_code FROM l2_claim_projection_outcomes o
            JOIN l2_claim_evidence e ON e.claim_id = o.claim_id
            WHERE o.target_kind = 'assertion' AND e.event_id = 'Sam'
        """) == [{"outcome": "skipped", "reason_code": "precedes_chat_choice"}]
        await store.forget_source_events(["Lee"])
        assert not await store.l2.list_current_assertions(entity_id="user:u1")
    finally:
        await store.shutdown()


@pytest.mark.asyncio
async def test_simultaneous_old_names_leave_a_gap_before_the_chat_choice(tmp_path, monkeypatch):
    store, adapter = await _open_store(tmp_path, "{}")
    start = time.time() - 500
    try:
        await _address(store, adapter, monkeypatch, "Lee", start + 300)
        for name in ("Kim", "Sam"):
            await _address(store, adapter, monkeypatch, name, start + 100, imported="frontmatter")
        await _address(store, adapter, monkeypatch, "Ari", start, imported="frontmatter")
        visible = await _read(store, """
            SELECT trait_value, valid_to FROM tom_trait_assertions WHERE status != 'archived' ORDER BY valid_from
        """)
        assert visible == [
            {"trait_value": "Ari", "valid_to": start + 100},
            {"trait_value": "Lee", "valid_to": None},
        ]
    finally:
        await store.shutdown()
