"""An entity requires an independent surface in eligible source text."""

import pytest

from magi.memory.l2.claim_spans import ClaimSpanIndex
from magi.memory.l2.entities.catalog import L2EntityCatalog
from magi.memory.l2.llm_extraction import _normalize_phase1_contract
from magi.memory.l2.models import L2BatchEvent, L2EventWindow, L2Phase1Result
from magi.memory.l2.pipeline import L2Pipeline
from magi.memory.l2.pipeline.claim_grounding import ground_phase1_fact_claims
from magi.memory.l2.prompt_evidence_refs import evidence_ref_labels


@pytest.mark.parametrize(("value", "name"), [("哈基米或者子涵", "子涵"), ("Stone and Pine", "Pine"), ("It", "It")])
async def test_profile_value_does_not_own_namesakes_in_the_window(tmp_path, value, name):
    events = [
        L2BatchEvent("address", f"Call me {value}, I also use GitHub."),
        L2BatchEvent("title", f"I read the book {name}."),
        L2BatchEvent("quotation", f"> {name}"),
        L2BatchEvent("assistant", f"{name}?", author_type="assistant"),
    ]
    window = L2EventWindow(events=events)
    refs = evidence_ref_labels(window, None)
    payload = {
        "entities": [
            {"referent_kind": "entity", "surface": surface, "entity_type": kind,
             "confidence": 0.98, "evidence_ref": ref}
            for surface, kind, ref in [
                (value, "concept", "E1.S1"), (name, "media", "E2.S1"), ("GitHub", "software", "E1.S1"),
                (name, "media", "E1.S1"), (name, "media", "E3.S1"), (name, "media", "E4.S1"),
            ]
        ],
        "fact_claims": [{
            "assertion_mode": "asserted", "subject_ref": "user:self", "object_ref": value,
            "predicate": "PREFERRED_FORM_OF_ADDRESS", "object_type": "concept", "evidence_ref": "E1.S1",
            "temporal_cue": "stable",
        }],
    }
    _normalize_phase1_contract(
        payload, window, ref_labels=refs, claim_spans=ClaimSpanIndex.build(window, refs),
    )
    result = L2Phase1Result.from_dict(payload)
    assert ground_phase1_fact_claims(result, window)["kept"] == 1

    catalog = L2EntityCatalog(db_path=str(tmp_path / "memory.db"), vector_enabled=False)
    pipeline = L2Pipeline(None, entity_catalog=catalog)
    try:
        resolved = await pipeline.entities.resolve_phase1_entities(window, result)
        assert {(r.mention_text, r.entity_type, tuple(r.evidence_event_ids)) for r in resolved} == {
            (name, "media", ("title",)), ("GitHub", "software", ("address",)),
        }
        assert {row["canonical_name"] for row in await catalog.list_entities()} == {name, "GitHub"}
    finally:
        await pipeline.shutdown()


async def test_only_literal_surface_binds_evidence_including_same_message(tmp_path):
    event = L2BatchEvent("work", "Call me Robin. My friend Robin likes the band Home.")
    other = L2BatchEvent("ordinary", "She went home. Another title.")
    window = L2EventWindow(events=[event, other])
    refs = evidence_ref_labels(window, None)
    payload = {
        "entities": [
            {"referent_kind": "entity", "surface": "Robin", "evidence_ref": "E1.S2", "entity_type": "person", "confidence": 0.95},
            {"referent_kind": "entity", "surface": "Home", "evidence_ref": "E1.S2", "normalized_name": "Another title",
             "entity_type": "group", "confidence": 0.95},
        ],
        "fact_claims": [{
            "assertion_mode": "asserted", "subject_ref": "user:self", "object_ref": "Robin",
            "predicate": "PREFERRED_FORM_OF_ADDRESS", "object_type": "concept", "evidence_ref": "E1.S1",
            "temporal_cue": "stable",
        }],
    }
    _normalize_phase1_contract(
        payload, window, ref_labels=refs, claim_spans=ClaimSpanIndex.build(window, refs),
    )
    result = L2Phase1Result.from_dict(payload)
    assert ground_phase1_fact_claims(result, window)["kept"] == 1
    catalog = L2EntityCatalog(db_path=str(tmp_path / "memory.db"), vector_enabled=False)
    pipeline = L2Pipeline(None, entity_catalog=catalog)
    try:
        resolved = await pipeline.entities.resolve_phase1_entities(window, result)
        assert {item.mention_text: item.evidence_event_ids for item in resolved} == {
            "Robin": ["work"], "Home": ["work"],
        }
        assert {row["canonical_name"] for row in await catalog.list_entities()} == {"Robin", "Home"}
    finally:
        await pipeline.shutdown()


async def test_catalog_rechecks_bound_event_before_using_a_model_identity(tmp_path):
    from dataclasses import replace

    event = L2BatchEvent("work", "I use Atlas.", user_id="owner", session_id="room")
    window = L2EventWindow(events=[event])
    refs = evidence_ref_labels(window, None)
    payload = {"fact_claims": [], "entities": [{
        "referent_kind": "entity", "surface": "Atlas", "evidence_ref": "E1.S1",
        "entity_type": "software", "confidence": 0.98,
    }]}
    _normalize_phase1_contract(
        payload, window, ref_labels=refs, claim_spans=ClaimSpanIndex.build(window, refs),
    )
    result = L2Phase1Result.from_dict(payload)
    assert len(result.entities) == 1
    catalog = L2EntityCatalog(db_path=str(tmp_path / "memory.db"), vector_enabled=False)
    pipeline = L2Pipeline(None, entity_catalog=catalog)
    try:
        for change in (
            {"user_id": "other"}, {"session_id": "outside"}, {"content": "I use Atlas. Not really."},
            {"author_type": "assistant"}, {"event_id": "different"},
        ):
            altered = L2EventWindow(events=[replace(event, **change)])
            assert not await pipeline.entities.resolve_phase1_entities(altered, result)
        assert not await catalog.list_mentions()
    finally:
        await pipeline.shutdown()
