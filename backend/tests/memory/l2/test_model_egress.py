"""Privacy regressions inspect the actual JSON body serialized by the provider SDK."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.memory_model_transport import summary_transport
from magi.config.memory_models import PrivacyFilterSettings
from magi.llm import LLMScenario
from magi.memory import model_egress
from magi.config import get_config
from magi.memory.l2.llm_service import L2LLMService
from magi.memory.l2.model_egress import bind_recipient
from magi.memory.l2.models import (
    L2BatchEntityResolutionItem, L2BatchEvent, L2EntityCandidate, L2EntityResolutionMention,
    L2EventWindow, L2HistoryContext,
)
from magi.memory.l2.pipeline import L2Pipeline
from magi.memory.l2.pipeline.extraction import build_l2_extraction_plan
from .test_pipeline import _make_memory_event

PRIVATE = {"exclude_from_llm": True}
ACCOUNT = "123-45-6789"
SOURCE_ID = "4111111111111111"
PUBLIC = "I like the lighthouse reading club."
EMPTY = {"entities": [], "resolved_refs": [], "fact_claims": []}
SELF = {"entity_ref": "user:self", "entity_type": "user"}


@pytest.fixture(autouse=True)
def fixed_privacy_settings(monkeypatch):
    monkeypatch.setattr(model_egress, "resolve_privacy_filter_settings", lambda: PrivacyFilterSettings(
        blocked_domain_patterns=["private.invalid"], blocked_path_patterns=["*.vault"],
    ))


def model(*, local=False, responses):
    return summary_transport(
        local=local,
        replies=[reply if isinstance(reply, str) else json.dumps(reply) for reply in responses],
    )


@pytest.mark.parametrize("local", [False, True], ids=["cloud", "local"])
async def test_phase1_transport_filters_each_complete_source_before_retry(local):
    events = [
        L2BatchEvent("private", "PRIVATE_CURRENT", metadata_json=PRIVATE),
        L2BatchEvent.from_dict({"event_id": "serialized", "content": "PRIVATE_JSON", "metadata_json": json.dumps(PRIVATE)}),
        L2BatchEvent.from_dict({"event_id": "top", "content": "PRIVATE_TOP", "privacy_level": "private"}),
        L2BatchEvent("domain", "PRIVATE_DOMAIN", metadata_json={"url": "https://private.invalid/path"}),
        L2BatchEvent("path", "PRIVATE_PATH", metadata_json={"file_path": "/tmp/diary.vault"}),
        L2BatchEvent("email", f"PRIVATE_ACCOUNT {ACCOUNT}"),
        L2BatchEvent(SOURCE_ID, PUBLIC),
    ]
    window = L2EventWindow(events=events, history_contexts=[
        L2HistoryContext("h1", "PRIVATE_HISTORY", metadata_json=PRIVATE),
        L2HistoryContext("h2", "public historical context"),
    ])
    async with model(local=local, responses=["invalid JSON", EMPTY]) as (pool, bodies):
        await L2LLMService(pool).extract_phase1(
            event_window=window, focal_subject=SELF,
            context_messages=[
                {"content": "PRIVATE_RECENT", "metadata_json": PRIVATE},
                {"content": "public recent context"},
            ],
            existing_entities=[
                {"entity_id": "withheld", "canonical_name": "PRIVATE_ENTITY", "metadata_json": PRIVATE},
                {"entity_id": "public", "canonical_name": "Public Name"},
            ],
            extraction_instructions=f"Reviewer contact {ACCOUNT}",
        )
        assert len(bodies) == 2
        for body in bodies:
            text = json.loads(body)["messages"][-1]["content"]
            for visible in (PUBLIC, "public recent context", "public historical context", "Public Name"):
                assert visible in text
            for private in ("PRIVATE_CURRENT", "PRIVATE_JSON", "PRIVATE_TOP", "PRIVATE_DOMAIN", "PRIVATE_PATH", "PRIVATE_HISTORY",
                            "PRIVATE_ACCOUNT", "PRIVATE_ENTITY", "PRIVATE_RECENT", ACCOUNT):
                assert (private in text) == local
        assert "Output correction" in json.loads(bodies[-1])["messages"][-1]["content"]
    assert window.events[0].metadata_json == PRIVATE
    assert window.events[-1].event_id == SOURCE_ID


async def test_all_private_and_private_resolution_emit_no_request():
    async with model(responses=[]) as (pool, bodies):
        service = L2LLMService(pool)
        result = await service.extract_phase1(
            event_window=L2EventWindow(events=[L2BatchEvent("id", "PRIVATE_ONLY", metadata_json=PRIVATE)]),
            focal_subject=SELF,
        )
        resolutions = await service.resolve_entities_batch(items=[
            L2BatchEntityResolutionItem(
                "hidden", L2EntityResolutionMention("PRIVATE_ONLY", context_text="quoted text", source_metadata=PRIVATE),
                [L2EntityCandidate("alice", "Alice", "person")],
            ),
        ])
        assert not result.has_content and resolutions["hidden"].decision == "unresolved"
        assert bodies == []


async def test_only_disclosed_mentions_can_receive_a_resolution():
    response = {"resolutions": [
        {"mention_key": "hidden", "decision": "create_new_candidate", "confidence": 1},
        {"mention_key": "one", "decision": "match", "matched_entity_id": "bob", "confidence": 1},
        {"mention_key": "two", "decision": "match", "matched_entity_id": "bob", "confidence": 0.93},
    ]}
    async with model(responses=[response]) as (pool, bodies):
        results = await L2LLMService(pool).resolve_entities_batch(items=[
            L2BatchEntityResolutionItem("hidden", L2EntityResolutionMention("PRIVATE_ONLY", source_metadata=PRIVATE), []),
            L2BatchEntityResolutionItem("one", L2EntityResolutionMention("Alice"), []),
            L2BatchEntityResolutionItem("two", L2EntityResolutionMention("Bob"), [L2EntityCandidate("bob", "Bob", "person")]),
        ])
        assert len(bodies) == 1 and "PRIVATE_ONLY" not in bodies[0]
        assert results["hidden"].decision == "unresolved"
        assert results["one"].decision == "unresolved"
        assert results["two"].matched_entity_id == "bob"


async def test_mixed_entity_resolution_omits_only_private_mentions():
    async with model(responses=[{"resolution": {"decision": "unresolved"}}]) as (pool, bodies):
        service = L2LLMService(pool)
        results = await service.resolve_entities_batch(items=[
            L2BatchEntityResolutionItem("hidden", L2EntityResolutionMention("PRIVATE_MENTION", source_metadata=PRIVATE), []),
            L2BatchEntityResolutionItem("public", L2EntityResolutionMention("Alice", context_text="public identity context"), []),
        ])
        assert set(results) == {"hidden", "public"}
        assert len(bodies) == 1
        assert "PRIVATE_MENTION" not in str(bodies[0])
        assert "public identity context" in str(bodies[0])


async def test_strict_cloud_reviewer_cannot_receive_local_only_draft(monkeypatch):
    monkeypatch.setattr(get_config().agent.memory.l2, "strict_core_self_report_review", True)
    claim = {
        "subject_ref": "user:self", "subject_type": "user", "predicate": "LIKES",
        "object_ref": "lighthouse reading club", "object_type": "topic", "fact_kind": "stable_preference",
        "specificity": "concrete", "polarity": "positive", "temporal_cue": "unspecified",
        "assertion_mode": "asserted", "evidence_mode": "direct",
        "evidence_ref": "E1.S1", "confidence": 0.95,
    }
    async with (
        model(local=True, responses=[{**EMPTY, "fact_claims": [claim]}] * 2) as (auxiliary, local_requests),
        model(responses=[{"reviews": [{"claim_index": 0, "verdict": "supported", "preference_scope": "general"}]}]) as (core, cloud_requests),
    ):
        service = L2LLMService(SimpleNamespace(get=lambda scenario: (core if scenario == LLMScenario.CORE else auxiliary).get(scenario)))
        window = L2EventWindow(events=[L2BatchEvent("public", PUBLIC)])
        private = await service.extract_phase1(
            event_window=window, focal_subject=SELF, context_messages=[{"content": "PRIVATE_CONTEXT", "metadata_json": PRIVATE}],
        )
        assert len(local_requests) == 1 and "PRIVATE_CONTEXT" in str(local_requests[0])
        assert cloud_requests == [] and private.fact_claims == []
        public = await service.extract_phase1(event_window=window, focal_subject=SELF)
        assert len(cloud_requests) == 1 and PUBLIC in str(cloud_requests[0])
        assert len(public.fact_claims) == 1


@pytest.mark.parametrize("local", [False, True], ids=["cloud", "local"])
async def test_pipeline_checks_original_rows_before_pinning_truncation_and_catalog_hints(local):
    primary = _make_memory_event(event_id="primary", content="Alice attends the public reading club.", timestamp=20)
    primary.session_seq = 5
    pinned = _make_memory_event(event_id="pinned", content="See https://private.invalid/new", timestamp=10)
    unsafe_body = _make_memory_event(event_id="unsafe-body", content="Ordinary preview", timestamp=9)
    private = _make_memory_event(event_id="private", content="PRIVATE_CURRENT", timestamp=8)
    private.metadata_json = {**PRIVATE, "structured_entity_hints": [
        {"mention_text": "PRIVATE_HINT", "canonical_name_hint": "PRIVATE_HINT", "entity_type": "person"},
    ]}
    rows = [pinned, unsafe_body, private, primary]
    l1 = AsyncMock()
    l1.get_pinned_payloads.return_value = {
        "pinned": "PRIVATE_PINNED", "unsafe-body": "PRIVATE_FROZEN followed by /tmp/notes.vault",
    }
    l1.query_session_event_window.return_value = [
        {"event_id": "recent", "author_type": "user", "session_seq": 2, "content": "PRIVATE_RECENT", "metadata_json": PRIVATE},
    ]
    l1.search_events.return_value = [
        {"event_id": "history", "session_id": "previous", "content": "PRIVATE_HISTORY", "metadata_json": PRIVATE},
    ]
    l1.get_active_event.return_value = {
        "event_id": "identity", "content": "PRIVATE_PREVIEW " + "x" * 500 + " https://private.invalid/end",
    }
    candidate = {
        "entity_id": "person:1", "canonical_name": "Alice", "entity_type": "person",
        "aliases": ["PRIVATE_ALIAS"], "evidence_event_ids": ["identity"],
    }
    catalog = AsyncMock()
    catalog.resolve_query_entities.return_value = [candidate]
    catalog.describe_resolution_candidates.return_value = [candidate]
    catalog.list_entities.return_value = []
    async with model(local=local, responses=[EMPTY]) as (pool, bodies):
        service = L2LLMService(pool)
        host = L2Pipeline(None, l1_store=l1, entity_catalog=catalog, llm_service=service)
        host.entity_hints.upsert_structured_hint_entities = AsyncMock()
        host.extraction._prepare_direct_graph_writes = AsyncMock(return_value=([], 0))
        plan = build_l2_extraction_plan(rows)
        job = SimpleNamespace(attempt_key="attempt", bucket_key="batch", projection_leases=[])
        with bind_recipient(service):
            batch = await host.extraction._prepare_extraction_batch(plan, plan.primary, job=job)
            await service.extract_phase1(
                event_window=batch.event_window, focal_subject=batch.focal_subject,
                context_messages=batch.context_messages, existing_entities=batch.existing_entities,
            )
        assert len(bodies) == 1
        prompt = json.loads(bodies[0])["messages"][-1]["content"]
        assert primary.content in prompt and "person:1" in prompt
        for private_text in ("PRIVATE_PINNED", "PRIVATE_FROZEN", "PRIVATE_CURRENT", "PRIVATE_HINT",
                             "PRIVATE_RECENT", "PRIVATE_HISTORY", "PRIVATE_PREVIEW", "PRIVATE_ALIAS"):
            assert (private_text in prompt) == local
        assert l1.query_session_event_window.await_args.kwargs["include_metadata_json"]
        assert batch.event_window.event_ids == ([r.event_id for r in rows] if local else ["primary"])
        assert pinned.content == "See https://private.invalid/new"
        assert all("identity_evidence" not in item for item in catalog.resolve_query_entities.return_value)
