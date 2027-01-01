"""Passive telemetry can supply graph endpoints but cannot pre-classify raw page titles."""

import sqlite3

import pytest

from _shared.entity_mentions import cited_entities
from magi_plugin_sdk.contracts import ExtractionProfileSpec

from _shared.memory_stores import build_l1_store
from _shared.db_schema import apply_chain_schema
from magi.memory.event_contracts import MemoryDomain
from magi.memory.evidence import classify_event_evidence, resolve_l2_policy
from magi.memory.l2.extraction_profiles import ExtractionProfile, resolve_extraction_profile
from magi.memory.l2.models import L2BatchEvent, L2Phase1Entity, L2Phase1Result
from magi.memory.l2.pipeline.validation.passive_hint_guard import (
    is_admissible_passive_structured_hint,
)

from .test_pipeline import _build_pipeline, _make_memory_event

HEADLINE = "(6 封私信) 一个月过去了，尊界刹车事件的三部门下场“三司会审”调查结果如何？为什么看起来静悄悄了？"


@pytest.fixture
async def pipeline(tmp_path):
    instance = await _build_pipeline(temp_dir=str(tmp_path))
    try:
        yield instance
    finally:
        await instance.shutdown()


def _hint(name, kind="media"):
    return {"mention_text": name, "entity_type": kind}


def _viewed(ref, kind="software"):
    return {
        "subject_ref": "user:self",
        "subject_type": "user",
        "predicate": "VIEWED",
        "object_ref": ref,
        "object_type": kind,
        "origin_mode": "source_structured",
        "fact_kind": "interaction_evidence",
    }


def _visit(*, hints=(), graph=()):
    event = _make_memory_event(
        event_id="visit", content=" / ".join(h["mention_text"] for h in hints) or HEADLINE
    )
    event.source = "chrome_history"
    event.event_type = "WEB_VISIT"
    event.author_type = "external"
    event.memory_domain = MemoryDomain.EXTERNAL_ACTIVITY
    event.metadata_json = {
        "structured_entity_hints": list(hints),
        "structured_graph_hints": list(graph),
    }
    return event


async def _graph_candidates(pipeline, event):
    return pipeline.graph_hints.build_structured_graph_candidates(
        event=event,
        profile=resolve_extraction_profile(event),
        catalog_name_index=await pipeline.entity_evidence.build_catalog_name_index(),
        policy=resolve_l2_policy(classify_event_evidence(event)),
        evidence_event_ids=[event.event_id],
    )


async def test_passive_unreferenced_entity_hints_do_not_eagerly_pollute_catalog_or_spawn_reviews(
    pipeline,
):
    types = {"Apple Developer": "software", "豆瓣": "software", "欧阳修": "person"}
    event = _visit(
        hints=[_hint(name) for name in (*types, HEADLINE, "斌斌 (吃包辣条再团) 的抖音直播间")]
    )
    profile = resolve_extraction_profile(event)
    catalog = pipeline.state.entity_catalog
    assert await pipeline.entity_hints.upsert_structured_hint_entities(event, profile=profile) == 0
    assert await catalog.list_entities() == []
    for evidence in (event, L2BatchEvent.from_dict(event.to_dict())):
        existing = []
        pipeline.entity_hints.inject_structured_entity_hints(evidence, existing, profile=profile)
        assert existing == []

    result = L2Phase1Result(
        entities=[
            L2Phase1Entity(surface=name, normalized_name=name, entity_type=kind, confidence=1.0)
            for name, kind in types.items()
        ]
    )
    await pipeline.entities.resolve_phase1_entities(
        *cited_entities([event], result, "E1.S1"),
        allowed_entity_types=profile.allowed_entity_types,
    )
    assert {
        row["canonical_name"]: row["entity_type"] for row in await catalog.list_entities()
    } == types
    with sqlite3.connect(catalog.db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM entity_identity_reviews").fetchone() == (0,)


async def test_passive_valid_graph_hint_still_materializes_clean_endpoint(pipeline):
    event = _visit(graph=[_viewed("site:google.com")])
    assert (
        await pipeline.entity_hints.upsert_structured_hint_entities(
            event, profile=resolve_extraction_profile(event)
        )
        == 1
    )
    rows = await pipeline.state.entity_catalog.list_entities()
    assert [(r["entity_id"], r["canonical_name"], r["entity_type"]) for r in rows] == [
        ("site:google.com", "google.com", "software"),
    ]
    candidates, rejected = await _graph_candidates(pipeline, event)
    assert rejected == 0
    assert [row["object_id"] for row in candidates] == ["site:google.com"]


@pytest.mark.parametrize(
    "ref", [HEADLINE, f"media:{HEADLINE}", "media:https://example.org", "media:clean-id"]
)
async def test_passive_noisy_page_title_graph_hint_is_rejected(pipeline, tmp_path, ref):
    hint = {**_hint(HEADLINE), "resolved_entity_id": "media:clean-id"}
    event = _visit(hints=[hint], graph=[_viewed(ref, "media")])
    path = str(tmp_path / "l1.db")
    apply_chain_schema("l1", path)
    l1 = build_l1_store(db_path=path, vector_enabled=False)
    await l1.initialize()
    try:
        await l1.store(event)
        before = await l1.get_event(event.event_id)
        assert before["content"] == HEADLINE
        assert (
            await pipeline.entity_hints.upsert_structured_hint_entities(
                event, profile=resolve_extraction_profile(event)
            )
            == 0
        )
        assert await pipeline.state.entity_catalog.list_entities() == []
        assert await _graph_candidates(pipeline, event) == ([], 1)
        assert await l1.get_event(event.event_id) == before
    finally:
        await l1.shutdown()


async def test_passive_profile_opt_in_allows_clean_unreferenced_hints_but_still_blocks_chrome(
    pipeline,
):
    event = _visit(
        hints=[
            _hint("Miles Davis", "person"),
            _hint(HEADLINE, "person"),
            _hint("Apple Developer", "software"),
        ]
    )
    profile = ExtractionProfile(
        profile_id="source.catalog",
        structured_allowed_entity_types=frozenset({"person"}),
        materialize_unreferenced_entity_hints=True,
    )
    assert await pipeline.entity_hints.upsert_structured_hint_entities(event, profile=profile) == 1
    existing = []
    pipeline.entity_hints.inject_structured_entity_hints(event, existing, profile=profile)
    assert [item["canonical_name"] for item in existing] == ["Miles Davis"]
    assert [
        item["entity_type"] for item in await pipeline.state.entity_catalog.list_entities()
    ] == ["person"]


async def test_user_authored_hints_and_grounded_works_are_unaffected(pipeline):
    works = ["I Want to Hold Your Hand", "我想吃掉你的胰脏", "!!!"]
    event = _make_memory_event(event_id="works", content=" / ".join(works))
    event.metadata_json = {"structured_entity_hints": [_hint(name) for name in works]}
    profile = resolve_extraction_profile(event)
    assert await pipeline.entity_hints.upsert_structured_hint_entities(
        event, profile=profile
    ) == len(works)
    existing = []
    pipeline.entity_hints.inject_structured_entity_hints(event, existing, profile=profile)
    assert {item["canonical_name"] for item in existing} == set(works)


@pytest.mark.parametrize("opt_in", [True, False, None])
def test_resolve_extraction_profile_injects_passive_entity_hygiene_for_custom_plugin_profiles(
    opt_in,
):
    spec = ExtractionProfileSpec(
        profile_id="source.chrome",
        source_types=["chrome_history"],
        phase1_instructions="Plugin-specific rules.",
        materialize_unreferenced_entity_hints=opt_in,
    )
    from magi.memory.l2.extraction_profiles import build_extraction_profile_registry

    profile = resolve_extraction_profile(_visit(), profile_registry=build_extraction_profile_registry([spec]))
    assert profile.profile_id == spec.profile_id
    assert profile.extraction_instructions.startswith("Passive external-activity observations")
    assert profile.extraction_instructions.endswith(spec.phase1_instructions)
    assert profile.allows_eager_unreferenced_entity_hints(passive_external=True) == bool(opt_in)


def test_passive_shape_validation_is_independent_of_sentence_length():
    assert all(
        is_admissible_passive_structured_hint(name)
        for name in (
            "Apple Developer",
            "豆瓣",
            "欧阳修",
            "github.com",
            "asukaonly/magi",
            "1984",
            "!!!",
            "Home",
            "Do Androids Dream of Electric Sheep?",
            "The Unexpected Journey of a Bird That Never Learned How to Fly South for Winter",
            "Alice, the Last Crossing of the Northern Road",
            "为什么穿过树林的那条小路消失了？",
        )
    )
    assert not any(
        is_admissible_passive_structured_hint(name)
        for name in (
            HEADLINE,
            "https://example.com",
            "search?q=music",
            "x" * 201,
            "two\nlines",
        )
    )


async def test_only_an_admissible_matching_graph_reference_unlocks_a_passive_hint(pipeline):
    hints = [_hint("豆瓣", "software"), _hint("豆瓣"), _hint("Unrelated", "software")]
    hints[0].update(canonical_name_hint="Douban", source_entity_key="douban")
    event = _visit(
        hints=hints,
        graph=[
            _viewed("Douban"),
            {**_viewed("Unrelated"), "origin_mode": "heuristic"},
        ],
    )
    profile = resolve_extraction_profile(event)
    assert await pipeline.entity_hints.upsert_structured_hint_entities(event, profile=profile) == 1
    existing = []
    pipeline.entity_hints.inject_structured_entity_hints(event, existing, profile=profile)
    assert [(item["canonical_name"], item["entity_type"]) for item in existing] == [
        ("Douban", "software")
    ]
    candidates, rejected = await _graph_candidates(pipeline, event)
    assert rejected == 1
    assert [item["object_id"] for item in candidates] == [existing[0]["entity_id"]]


async def test_mixed_batch_uses_each_sources_policy_for_catalog_and_context(pipeline):
    from magi.memory.l2.models import L2EventWindow
    from magi.memory.l2.pipeline.extraction import resolve_extraction_events

    visit = _visit(hints=[_hint("Apple Developer")])
    contact = _visit(hints=[_hint("Miles Davis", "person")])
    contact.source, contact.event_id = "verified_contacts", "contact"
    pipeline.state.extraction_profile_provider = lambda: [
        ExtractionProfileSpec(
            profile_id="source.contacts",
            source_types=["verified_contacts"],
            materialize_unreferenced_entity_hints=True,
        )
    ]
    events = [visit, contact]
    eligible = []
    for event in events:
        classification = classify_event_evidence(event)
        eligible.append((event, classification, resolve_l2_policy(classification)))
    window = L2EventWindow(events=resolve_extraction_events(events, {}))
    existing = await pipeline.extraction._load_batch_existing_entities(
        eligible, event_window=window
    )
    assert [item["canonical_name"] for item in existing] == ["Miles Davis"]
    assert [r["canonical_name"] for r in await pipeline.state.entity_catalog.list_entities()] == [
        "Miles Davis"
    ]


@pytest.mark.parametrize(("title", "attributes", "accepted"), [
    ("(500) Days of Summer", {"semantic_role": "work"}, True),
    ("[1984]", {"semantic_role": "work"}, True),
    ("Do Androids Dream of Electric Sheep?", {"semantic_role": "work"}, True),
    ("设置", {"semantic_role": "work"}, True),
    ("设置", {"object_role": "navigation"}, False),
    ("设置", {"object_role": "page_title", "semantic_role": "work"}, False),
    ("https://example.org/private", {"semantic_role": "work"}, False),
    ("lookup?q=music", {"semantic_role": "work"}, False),
])
async def test_passive_object_role_controls_catalog_prompt_and_graph(pipeline, title, attributes, accepted):
    hint = {**_hint(title), **attributes, "source_entity_key": "record"}
    event = _visit(hints=[hint], graph=[_viewed(title, "media")])
    profile = resolve_extraction_profile(event)
    assert await pipeline.entity_hints.upsert_structured_hint_entities(event, profile=profile) == int(accepted)
    rows = await pipeline.state.entity_catalog.list_entities()
    existing = []
    pipeline.entity_hints.inject_structured_entity_hints(event, existing, profile=profile)
    assert [item["canonical_name"] for item in existing] == ([title] if accepted else [])
    assert [item["canonical_name"] for item in rows] == ([title] if accepted else [])
    edges, rejected = await _graph_candidates(pipeline, event)
    assert rejected == int(not accepted)
    assert [edge["object_id"] for edge in edges] == [row["entity_id"] for row in rows]


@pytest.mark.parametrize(("attributes", "eligible"), [
    ({}, False),
    ({"semantic_role": "page_title"}, False),
    ({"semantic_role": "work"}, True),
    ({"source_entity_key": "source-owned-work"}, True),
])
async def test_repeating_a_passive_display_label_does_not_establish_identity(pipeline, attributes, eligible):
    label = "Home"
    event = _visit(hints=[{**_hint(label), **attributes}], graph=[_viewed(label, "media")])
    profile = resolve_extraction_profile(event)
    assert await pipeline.entity_hints.upsert_structured_hint_entities(event, profile=profile) == int(eligible)
    candidates, rejected = await _graph_candidates(pipeline, event)
    assert (len(candidates), rejected) == (int(eligible), int(not eligible))
