"""Source-local identity resolution for personal nicknames in chat."""

from __future__ import annotations

import json

import pytest

from _shared.entity_mentions import cited_entities

from magi.core.sqlite import sqlite_connection_async
from magi.events.events import EventTypes
from magi.memory.l2.claim_spans import ClaimSpanIndex
from magi.memory.l2.batch_models import L2EventWindow
from magi.memory.l2.entities.catalog import L2EntityCatalog
from magi.memory.l2.models import L2BatchEvent, L2Phase1Entity, L2Phase1FactClaim, L2Phase1Result
from magi.memory.l2.person_aliases import bind_person_aliases
from magi.memory.l2.pipeline import L2Pipeline
from magi.memory.l2.pipeline.validation.graph_resolution import _declared_person_binding


def _event(event_id, content, **kwargs):
    return L2BatchEvent(
        event_id=event_id,
        content=content,
        source="chat",
        event_type=EventTypes.USER_MESSAGE,
        **kwargs,
    )


def _candidate(name, **kwargs):
    return L2Phase1Entity(surface=name, entity_type="person", confidence=0.96, **kwargs)


def _pipeline(path):
    return L2Pipeline(None, entity_catalog=L2EntityCatalog(db_path=str(path), vector_enabled=False))


async def _project(pipeline, events, result, *refs):
    return await pipeline.entities.resolve_phase1_entities(
        *cited_entities(events, result, *refs),
    )


def _bound(event, name, alias, name_ref="E1.S1", alias_ref="E1.S1"):
    index = ClaimSpanIndex.build(L2EventWindow(events=[event]), {event.event_id: name_ref.partition(".")[0]})
    [item] = bind_person_aliases(
        [dict(name=name, alias=alias, name_ref=name_ref, alias_ref=alias_ref)], index
    )
    return item


@pytest.mark.asyncio
async def test_declared_nickname_uses_new_contact_and_separate_event_evidence(tmp_path):
    path = tmp_path / "memory.db"
    pipeline = _pipeline(path)
    first = _event("coworker", "同事林舟跟我一起上夜班，我平时叫他老林。")
    second = _event("neighbor", "我的邻居叫林川，我平时也叫他老林，他经常帮我收快递。")
    result = L2Phase1Result(
        person_alias_declarations=[
            _bound(first, "林舟", "老林")
        ]
    )
    first_mentions = await _project(pipeline, [first], result)
    first_id = first_mentions[0].resolved_entity_id
    assert (
        first_id and (await pipeline.state.entity_catalog.resolve_alias("老林"))["entity_id"] == first_id
    )

    second_result = L2Phase1Result(
        entities=[_candidate("林川", is_new=False), _candidate("老林", resolved_id=first_id)],
        person_alias_declarations=[_bound(second, "林川", "老林")],
    )
    second_mentions = await _project(pipeline, [second], second_result, "E1.S1")
    second_id = second_mentions[0].resolved_entity_id
    assert second_id and second_id != first_id
    assert {(m.mention_text, m.resolved_entity_id) for m in second_mentions} == {
        ("林川", second_id),
        ("老林", second_id),
    }
    split = await pipeline.state.entity_catalog.resolve_alias("老林")
    assert split["entity_id"] is None and split["candidate_count"] == 2
    # Repeat the source after reopening the catalog, including its rejected model ID.
    reopened = _pipeline(path)
    assert all(
        m.resolved_entity_id == second_id for m in await _project(reopened, [second], second_result, "E1.S1")
    )
    async with sqlite_connection_async(str(path)) as db:
        rows = await db.execute_fetchall(
            "SELECT entity_id, event_id FROM entity_name_evidence WHERE display_name = '老林'"
        )
    assert set(map(tuple, rows)) == {(first_id, "coworker"), (second_id, "neighbor")}

    claim = L2Phase1FactClaim(
        subject_ref=first_id,
        subject_type="person",
        predicate="KNOWS",
        object_ref="林川",
        object_type="person",
        subject_surface="林舟",
        object_surface="林川",
        supporting_event_ids=["neighbor"],
        evidence_text="林舟认识林川",
    )
    assert _declared_person_binding(claim, second_mentions, role="subject") == (True, first_id)
    assert _declared_person_binding(claim, second_mentions, role="object") == (True, second_id)
    claim.evidence_text = "他经常帮我收快递"
    claim.object_ref = first_id
    claim.object_surface = None
    assert _declared_person_binding(claim, second_mentions, role="object") == (True, None)


@pytest.mark.asyncio
async def test_batch_two_declarations_for_one_nickname_and_source_forgetting(
    tmp_path, l2_store_with_schema
):
    store = l2_store_with_schema
    pipeline = _pipeline(store.db_path)
    first = _event("alpha", "My colleague Riley goes by Red.")
    second = _event("beta", "Morgan, my neighbor, also goes by Red.")
    result = L2Phase1Result(
        entities=[_candidate("Red")],
        person_alias_declarations=[
            _bound(first, "Riley", "Red"),
            _bound(second, "Morgan", "Red", "E2.S1", "E2.S1"),
        ],
    )
    mentions = await _project(pipeline, [first, second], result, "E1.S1")
    ids = {m.evidence_event_ids[0]: m.resolved_entity_id for m in mentions}
    assert len(set(ids.values())) == 2
    for event_id, name in (("alpha", "Riley"), ("beta", "Morgan")):
        alias_claim = L2Phase1FactClaim(
            object_ref="Red",
            object_type="person",
            evidence_text="Red",
            supporting_event_ids=[event_id],
        )
        assert _declared_person_binding(alias_claim, mentions, role="object") == (
            True,
            ids[event_id],
        )
        assert {m.mention_text for m in mentions if m.evidence_event_ids == [event_id]} == {
            name,
            "Red",
        }
    await store.forget_source_events(["beta"], reason="test")
    assert (await pipeline.state.entity_catalog.resolve_alias("Red"))["entity_id"] == ids["alpha"]
    assert not await _project(pipeline, [second], result, "E1.S1")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "content", ["我认识林川，我叫他老林。以上是假设。", "我从来不叫林川老林。", "我认识林川，我叫他老林。"]
)
async def test_entity_hints_cannot_supply_an_omitted_naming_decision(tmp_path, content):
    pipeline = _pipeline(tmp_path / "memory.db")
    event = _event("missing", content)
    index = ClaimSpanIndex.build(L2EventWindow(events=[event]), {"missing": "E1"})
    span = index.by_ref["E1.S1"]
    result = L2Phase1Result(
        entities=[
            _candidate("林川", alias_signals=["老林"]), _candidate("老林", normalized_name="林川"),
        ],
        fact_claims=[
            L2Phase1FactClaim(
                subject_ref="user:self", predicate="KNOWS", object_type="person", object_ref="林川",
                assertion_mode="asserted", evidence_text=span.text, evidence_span=span,
                supporting_event_ids=[event.event_id],
            )
        ],
    )
    mentions = await _project(pipeline, [event], result, "E1.S1")
    assert not any(m.declared_person for m in mentions)
    assert not await pipeline.state.entity_catalog.person_alias_owners("老林")


@pytest.mark.asyncio
async def test_rejected_identification_is_not_recovered_from_an_entity_or_a_clause(tmp_path):
    from .test_claim_text_pipeline import _entity, _ingest, _open_store

    payload = {
        "entities": [
            _entity("林川", "林川", "person", alias_signals=["老林"]),
            _entity("老林", "林川", "person"),
        ],
        "fact_claims": [],
        "person_alias_declarations": [
            {"name": "林川", "name_ref": "E1.S1", "alias": "老林", "alias_ref": "E1.S1"},
        ],
    }
    store, adapter = await _open_store(tmp_path, json.dumps(payload, ensure_ascii=False))
    adapter.review_response = json.dumps({"reviews": [{"claim_index": 0, "verdict": "unsupported"}]})
    try:
        text = "我认识林川，我叫他老林。以上是假设。"
        await _ingest(store, event_id="hypothesis", content=text)
        [review] = adapter.review_calls
        assert text in review["prompt"]
        assert not await store.l2_entity_catalog.person_alias_owners("老林")
    finally:
        await store.shutdown()


@pytest.mark.asyncio
async def test_model_id_cannot_introduce_a_nickname(tmp_path):
    pipeline = _pipeline(tmp_path / "memory.db")
    catalog = pipeline.state.entity_catalog
    await catalog.upsert_entity(entity_id="known", canonical_name="林川", entity_type="person")
    event = _event("missing", "我昨天遇到老林了。")
    result = L2Phase1Result(entities=[_candidate("老林", resolved_id="known")])
    assert not await _project(pipeline, [event], result, "E1.S1")
    assert not await catalog.person_alias_owners("老林")


def test_name_and_nickname_need_distinct_occurrences_in_one_current_authored_event():
    events = [
        _event("one", "Morgan came over."),
        _event("two", "I call her Mo."),
        _event("three", "> Morgan goes by Mo."),
        _event("four", "Morgan goes by Mo.", author_type="assistant"),
    ]
    spans = ClaimSpanIndex.build(
        L2EventWindow(events=events), {e.event_id: f"E{i}" for i, e in enumerate(events, 1)}
    )
    for left, right in [(1, 2), (1, 1), (3, 3), (4, 4)]:
        row = dict(name="Morgan", alias="Mo", name_ref=f"E{left}.S1", alias_ref=f"E{right}.S1")
        assert not bind_person_aliases([row], spans)


@pytest.mark.asyncio
@pytest.mark.parametrize("subject", ["cited", "name_only", "conflict"])
async def test_two_people_in_one_relationship_keep_their_own_persisted_endpoints(
    tmp_path, subject
):
    from .test_claim_text_pipeline import _entity, _ingest, _open_store, _response

    prior_id = "person:zhou"
    content = "我的邻居叫林川，我平时也叫他老林。林舟认识林川。"
    payload = json.loads(
        _response(
            evidence_ref="E1.S2",
            subject_ref=prior_id if subject == "conflict" else "林舟",
            subject_type="person",
            object_ref="林川",
            object_type="person",
            predicate="KNOWS",
            fact_kind="explicit_fact",
            entities=[
                _entity("林川", "林川", "person", alias_signals=["老林"], resolved_id=prior_id),
            ] + ([{
                **_entity("林舟", "林舟", "person", resolved_id=prior_id), "evidence_ref": "E1.S2",
            }] if subject == "cited" else []),
        )
    )
    payload["person_alias_declarations"] = [
        {
            "name": "林川", "name_ref": "E1.S1", "alias": "老林", "alias_ref": "E1.S1",
        }
    ]
    store, _ = await _open_store(tmp_path, json.dumps(payload, ensure_ascii=False))
    try:
        await store.l2_entity_catalog.upsert_entity(
            entity_id=prior_id,
            canonical_name="林舟",
            entity_type="person",
            source_event_ids=["prior"],
        )
        await store.l2_entity_catalog.add_alias(
            entity_id=prior_id,
            alias_text="老林",
            confidence=1.0,
            source_event_ids=["prior"],
        )
        await _ingest(store, event_id="introduction", content=content)
        (second_id,) = [
            row["entity_id"] for row in await store.l2_entity_catalog.find_by_canonical_name("林川")
        ]
        assert second_id != prior_id
        (claim,) = await store.l2.list_grounded_claims()
        refs = await store.l2.list_claim_entity_refs(claim_id=claim["claim_id"])
        if subject != "cited":
            # Neither a bare catalog name nor an ID rejected for Chuan establishes Zhou.
            assert {(row["ref_role"], row["entity_id"]) for row in refs} == {("object", second_id)}
            assert not await store.l2.list_current_relationships(subject_id=prior_id)
            assert not await store.l2.list_current_relationships(subject_id=second_id)
            return
        assert {(row["ref_role"], row["entity_id"]) for row in refs} == {
            ("subject", prior_id),
            ("object", second_id),
        }
        graph = await store.l2.list_current_relationships(subject_id=prior_id)
        assert [(row["object_id"], row["evidence_event_ids"]) for row in graph] == [
            (second_id, ["introduction"])
        ]
    finally:
        await store.shutdown()


@pytest.mark.asyncio
async def test_bare_shared_alias_cannot_attach_evidence_from_a_model_id_or_normalized_name(
    tmp_path,
):
    pipeline = _pipeline(tmp_path / "memory.db")
    first = _event("a", "我叫同学周凯阿凯。")
    second = _event("b", "我也叫邻居陈凯阿凯。")
    result = L2Phase1Result(
        person_alias_declarations=[
            _bound(first, "周凯", "阿凯"),
            _bound(second, "陈凯", "阿凯", "E2.S1", "E2.S1"),
        ]
    )
    introductions = await _project(pipeline, [first, second], result)
    first_id = introductions[0].resolved_entity_id
    second_id = introductions[-1].resolved_entity_id
    assert first_id and second_id and first_id != second_id
    bare = _event("bare", "今天和阿凯吵架了。")
    named = _event("named", "我说的阿凯指的是陈凯，昨天和他吵架了。")
    extracted = L2Phase1Result(
        entities=[
            _candidate("阿凯", normalized_name="周凯", resolved_id=first_id) for _ in range(4)
        ],
        person_alias_declarations=[_bound(named, "陈凯", "阿凯", "E2.S1", "E2.S1")],
    )
    both = _event("both", "阿凯昨天跟周凯吵了。")
    quoted = _event("quote", "> 我说的阿凯指的是周凯。")
    withheld = _event("withheld", named.content)
    output = await _project(
        pipeline, [bare, named, both, quoted, withheld], extracted, "E1.S1", "E2.S1", "E3.S1", "E5.S1",
    )
    assert all(quoted.event_id not in mention.evidence_event_ids for mention in output)
    assert {(m.evidence_event_ids[0], m.resolved_entity_id) for m in output} == {
        ("bare", None),
        ("named", second_id),
        ("both", None),
        ("withheld", None),
    }
    claim = L2Phase1FactClaim(
        object_ref=first_id,
        object_type="person",
        object_surface="阿凯",
        supporting_event_ids=["bare"],
        evidence_text=bare.content,
    )
    assert _declared_person_binding(claim, output, role="object") == (True, None)
    claim.supporting_event_ids = ["both"]
    claim.evidence_text = both.content
    assert _declared_person_binding(claim, output, role="object") == (True, None)
    async with sqlite_connection_async(pipeline.state.entity_catalog.db_path) as db:
        rows = await db.execute_fetchall(
            "SELECT entity_id FROM entity_name_evidence WHERE event_id = 'bare'"
        )
        assert not rows


def test_name_can_follow_a_longer_alias_that_contains_it():
    event = _event("intro", "Annie is my nickname for Ann.")
    assert _bound(event, "Ann", "Annie").locate(event) == event.content.rindex("Ann")


def test_declared_name_offset_uses_the_selected_snapshot_across_sentences():
    quote = "Morgan called."
    content = "> " + quote + "\n\n" + quote + " I call her Mo."
    event = _event("evt", content)
    proposal = _bound(event, "Morgan", "Mo", alias_ref="E1.S2")
    assert proposal.locate(event) == content.rindex("Morgan")
    assert proposal.locate(_event("evt", content + " Only joking.")) is None
    assert proposal.locate(_event("other", content)) is None
    assert proposal.locate(_event("evt", content, author_type="assistant")) is None


@pytest.mark.asyncio
async def test_declared_person_cannot_borrow_a_namesake_id_from_another_sentence(tmp_path):
    pipeline = _pipeline(tmp_path / "memory.db")
    catalog = pipeline.state.entity_catalog
    await catalog.upsert_entity(entity_id="person:known", canonical_name="林舟", entity_type="person")
    event = _event("meeting", "新同事林舟，我叫他老林。我弟弟林舟也来了。")
    result = L2Phase1Result(
        person_alias_declarations=[_bound(event, "林舟", "老林")],
        entities=[_candidate("林舟", is_new=False, resolved_id="person:known")],
    )
    try:
        mentions = await _project(pipeline, [event], result, "E1.S2")
        [declared_id] = await catalog.person_alias_owners("老林")
        assert declared_id != "person:known"
        assert {(item.mention_text, item.resolved_entity_id) for item in mentions} == {
            ("林舟", declared_id), ("老林", declared_id), ("林舟", "person:known"),
        }
    finally:
        await pipeline.shutdown()
