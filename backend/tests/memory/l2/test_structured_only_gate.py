"""Gate that lets a source-declared structured-only event skip LLM phase1/2.

When a source sets ``allow_llm_extraction=False`` (carried in ``metadata_json``),
L2 still does deterministic direct-writes but must NOT call the LLM extractor.
"""

import pytest

from magi.memory.l2.pipeline.extraction import event_allows_llm_extraction


class _Event:
    def __init__(self, metadata_json):
        self.metadata_json = metadata_json


@pytest.mark.parametrize(
    ("metadata", "allowed"),
    [
        (None, True),
        ({}, True),
        ({"activity_snapshot": {}}, True),
        ({"allow_llm_extraction": True}, True),
        ({"allow_llm_extraction": False}, False),
    ],
)
def test_source_extraction_flag_defaults_to_allowed_and_honors_explicit_restriction(
    metadata, allowed
):
    assert event_allows_llm_extraction(_Event(metadata)) is allowed


async def test_batch_admission_counts_each_event_and_excludes_other_keys(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock
    from magi.events.events import Event
    from magi.memory.event_contracts import normalize_runtime_event
    from magi.memory.l2.pipeline import L2Pipeline
    from magi.memory.l2.pipeline.state import L2PipelineStats
    from magi.memory.l2.pipeline.extraction_contracts import L2ExtractionEventDecision, L2ExtractionPlan
    from magi.memory.l2.promotion_counter import L2PromotionCounter

    host = L2Pipeline(None)
    host.state.stats = L2PipelineStats()
    host.state.promotion_counter = L2PromotionCounter(str(tmp_path / "counter.db"))
    host.extraction._load_batch_contexts = AsyncMock(return_value=([], []))
    host.extraction._resolve_batch_extraction_profile = Mock(return_value=SimpleNamespace(profile_id="source.browser"))
    host.entity_evidence.resolve_self_entity_id = Mock(return_value="user:self")
    host.extraction._fetch_pinned_payloads = AsyncMock(return_value={})
    host.extraction._load_batch_existing_entities = AsyncMock(return_value=[])
    host.entity_evidence.build_catalog_name_index = AsyncMock(return_value={})
    host.extraction._prepare_direct_graph_writes = AsyncMock(return_value=([], 0))
    decisions = []
    for event_id, key, override in [
        ("a1", "a", ""), ("b1", "b", ""), ("a2", "a", ""),
        ("a3", "a", ""), ("forced", "a", "force_structured_only"),
    ]:
        event = normalize_runtime_event(Event(
            event_id=event_id, type="UserMessage", source="browser",
            data={"content": event_id, "user_id": "u1"},
        ))
        event.metadata_json = {
            "promotion_key": key, "promotion_threshold": 3, "promotion_override": override,
        }
        decisions.append(L2ExtractionEventDecision(event, SimpleNamespace(evidence_class="external_observation"), SimpleNamespace(allow_graph_write=True)))
    plan = L2ExtractionPlan(decisions, decisions, decisions[-1], [item.event.event_id for item in decisions], None)
    job = SimpleNamespace(attempt_key="attempt:one", bucket_key="batch:one", projection_leases=[])
    batch = await host.extraction._prepare_extraction_batch(plan, decisions[-1], job=job)
    assert batch.event_window.event_ids == ["a3"]
    host.extraction._fetch_pinned_payloads.assert_awaited_once_with(["a3"])
    assert host.state.stats.events_model_admitted == 1
    assert batch.event_window.texts == ["a3"]
    assert batch.stored_event.event_id == "a3"
    assert batch.batch_event_ids == ["a1", "b1", "a2", "a3", "forced"]
    assert await host.state.promotion_counter.bump("browser", "a", "a3", threshold=3) == (3, True)
    assert await host.state.promotion_counter.bump("browser", "b", "b1", threshold=3) == (1, False)
