"""Source-local identity resolution for personal nicknames in chat."""

from __future__ import annotations

import json

import pytest

from magi.core.sqlite import sqlite_connection_async
from magi.events.events import EventTypes
from magi.memory.l2.claim_spans import ClaimSpanIndex
from magi.memory.l2.batch_models import L2EventWindow
from magi.memory.l2.entities.catalog import L2EntityCatalog
from magi.memory.l2.models import L2BatchEvent, L2Phase1Entity, L2Phase1FactClaim, L2Phase1Result
from magi.memory.l2.phase1_models import PersonAliasDeclaration
from magi.memory.l2.pipeline import L2Pipeline
from magi.memory.l2.pipeline.claim_persistence import _declared_person_binding
from magi.memory.l2.pipeline.entities.person_aliases import personal_alias_declarations
from magi.memory.l2.prompt_evidence_refs import restore_evidence_refs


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
    pipeline = L2Pipeline(None)
    pipeline.state.entity_catalog = L2EntityCatalog(db_path=str(path), vector_enabled=False)
    pipeline.state.llm_service = None
    return pipeline


async def _project(pipeline, events, result):
    return await pipeline.entities.resolve_phase1_entities(
        events[0],
        result,
        evidence_event_ids=[event.event_id for event in events],
        evidence_events=events,
    )


def _split_result(event, name, old_id, *, ref="E1.S1"):
    index = ClaimSpanIndex.build(L2EventWindow(events=[event]), {event.event_id: "E1"})
    span = index.by_ref[ref]
    return L2Phase1Result(
        entities=[_candidate(name, is_new=False), _candidate("老林", resolved_id=old_id)],
        fact_claims=[
            L2Phase1FactClaim(
                subject_ref="user:self",
                predicate="KNOWS",
                object_type="person",
                object_ref=name,
                assertion_mode="asserted",
                evidence_text=span.text,
                evidence_span=span,
                supporting_event_ids=[event.event_id],
            )
        ],
    )


def test_later_same_name_cannot_authorize_an_earlier_alias():
    event = _event("neighbor", "我的邻居叫林川，我平时也叫他老林。林川经常帮我收快递。")
    assert not personal_alias_declarations([event], _split_result(event, "林川", "old", ref="E1.S2"))
    wrong_object = _split_result(event, "林川", "old")
    wrong_object.fact_claims[0].object_ref = "老林"
    assert not personal_alias_declarations([event], wrong_object)


@pytest.mark.asyncio
async def test_split_nickname_uses_new_contact_and_separate_event_evidence(tmp_path):
    path = tmp_path / "memory.db"
    pipeline = _pipeline(path)
    first = _event("coworker", "同事林舟跟我一起上夜班，我平时叫他老林。")
    second = _event("neighbor", "我的邻居叫林川，我平时也叫他老林，他经常帮我收快递。")
    result = L2Phase1Result(
        person_alias_declarations=[
            PersonAliasDeclaration(first.event_id, "林舟", "老林", first.content)
        ]
    )
    first_mentions = await _project(pipeline, [first], result)
    first_id = first_mentions[0].resolved_entity_id
    assert (
        first_id and (await pipeline.state.entity_catalog.resolve_alias("老林"))["entity_id"] == first_id
    )

    second_result = _split_result(second, "林川", first_id)
    second_mentions = await _project(pipeline, [second], second_result)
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
        m.resolved_entity_id == second_id for m in await _project(reopened, [second], second_result)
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
            PersonAliasDeclaration(first.event_id, "Riley", "Red", first.content),
            PersonAliasDeclaration(second.event_id, "Morgan", "Red", second.content),
        ],
    )
    mentions = await _project(pipeline, [first, second], result)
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
    assert not await _project(pipeline, [second], result)


@pytest.mark.parametrize("mode,polarity", [("hypothetical", "positive"), ("asserted", "negative")])
@pytest.mark.asyncio
async def test_denied_or_hypothetical_alias_cannot_leak_through_entity_alias_signals(
    tmp_path, mode, polarity
):
    pipeline = _pipeline(tmp_path / "memory.db")
    event = _event("denial", "我从来不叫林川老林。")
    result = L2Phase1Result(
        entities=[_candidate("林川", alias_signals=["老林"]), _candidate("老林")],
        person_alias_declarations=[
            PersonAliasDeclaration(event.event_id, "林川", "老林", event.content, mode, polarity)
        ],
    )
    await _project(pipeline, [event], result)
    assert (await pipeline.state.entity_catalog.resolve_alias("老林"))["candidate_count"] == 0


@pytest.mark.parametrize(
    "text", ["陈岚和陈敏是校友，我平时叫她小陈。", "他原话是：“陈岚，我平时叫她小陈。”"]
)
def test_split_fallback_requires_one_grounded_antecedent(text):
    event = _event("ambiguous", text)
    result = _split_result(event, "陈岚", "old")
    result.entities.extend([_candidate("陈敏"), _candidate("小陈")])
    assert not personal_alias_declarations([event], result)


def test_declaration_requires_current_authored_quote_and_decodes_prompt_event_label():
    quote = "I call my teammate Julia Jules."
    payload = {
        "person_alias_declarations": [
            {
                "event_id": "#E1",
                "name": "Julia",
                "alias": "Jules",
                "evidence_text": quote,
                "assertion_mode": "asserted",
                "polarity": "positive",
            }
        ]
    }
    restore_evidence_refs(payload, {"evt": "E1"})
    result = L2Phase1Result.from_dict(json.loads(json.dumps(payload)))
    assert personal_alias_declarations([_event("evt", quote)], result)
    assert not personal_alias_declarations([_event("another", quote)], result)
    assert not personal_alias_declarations([_event("evt", "Today was sunny.")], result)
    assert not personal_alias_declarations([_event("evt", "> " + quote)], result)
    assert not personal_alias_declarations([_event("evt", quote, author_type="assistant")], result)


@pytest.mark.asyncio
@pytest.mark.parametrize("conflicting_subject_id", [False, True])
async def test_two_people_in_one_relationship_keep_their_own_persisted_endpoints(
    tmp_path, conflicting_subject_id
):
    from .test_claim_text_pipeline import _entity, _ingest, _open_store, _response

    prior_id = "person:zhou"
    content = "我的邻居叫林川，我平时也叫他老林。林舟认识林川。"
    payload = json.loads(
        _response(
            evidence_ref="E1.S2",
            subject_ref=prior_id if conflicting_subject_id else "林舟",
            subject_type="person",
            object_ref="林川",
            object_type="person",
            predicate="KNOWS",
            fact_kind="explicit_fact",
            entities=[
                _entity("林川", "林川", "person", alias_signals=["老林"], resolved_id=prior_id),
            ],
        )
    )
    payload["person_alias_declarations"] = [
        {
            "event_id": "E1",
            "name": "林川",
            "alias": "老林",
            "polarity": "positive",
            "evidence_text": content.split("。")[0],
            "assertion_mode": "asserted",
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
        if conflicting_subject_id:
            # The model incorrectly used Zhou's ID on the only extracted Chuan span.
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
            PersonAliasDeclaration(first.event_id, "周凯", "阿凯", first.content),
            PersonAliasDeclaration(second.event_id, "陈凯", "阿凯", second.content),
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
            _candidate("阿凯", normalized_name="周凯", resolved_id=first_id),
        ]
    )
    both = _event("both", "阿凯昨天跟周凯吵了。")
    quoted = _event("quote", "> 我说的阿凯指的是周凯。")
    output = await _project(pipeline, [bare, named, both, quoted], extracted)
    assert {(m.evidence_event_ids[0], m.resolved_entity_id) for m in output} == {
        ("bare", None),
        ("named", second_id),
        ("both", None),
        ("quote", None),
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


def test_declared_name_offset_is_in_the_original_authored_text():
    quote = "I call my teammate Julia Jules."
    content = "> " + quote + "\n\n" + quote.replace("teammate Julia", "teammate  Julia")
    event = _event("evt", content)
    proposal = PersonAliasDeclaration("evt", "Julia", "Jules", quote)
    assert personal_alias_declarations(
        [event], L2Phase1Result(person_alias_declarations=[proposal])
    ) == [
        (proposal, content.rindex("Julia")),
    ]
