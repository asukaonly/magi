"""Inspect SDK request bodies after summary evidence selection and prompt assembly."""

import json
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.memory_model_transport import summary_transport
from magi.memory.l3.models import L3Candidate
from magi.memory.l3.summary_store import L3SummaryStore

PUBLIC = "reading club public lighthouse"
PRIVATE = "reading club hidden manuscript"
PROTECTED_PATH = "reading club restricted appendix"
L2_LABEL = "mixed private episode title"
LEGACY = "unverified old summary"
BLOCKED_HISTORY = "private inherited source text"
SAFE_HISTORY = "public previous period"
FEATURE = "aggregate "
DRAFT = "读书会讨论了灯塔。"
REPAIRED = "读书会举行了聚会。"


def event(event_id, content, **metadata):
    return dict(
        event_id=event_id,
        content=content,
        timestamp=50.0,
        source="chat",
        memory_domain="user_authored",
        retention_class="durable",
        event_type="USER_MESSAGE",
        metadata=metadata,
        metadata_json=metadata,
        importance_score=0.8,
        author_type="user",
    )


class EvidenceRows:
    def __init__(self, *, private_only=False):
        self.rows = [
            event("hidden", PRIVATE, exclude_from_llm=True),
            event("blocked", PROTECTED_PATH, path="/private/project/.env"),
        ]
        if not private_only:
            self.rows.append(event("public", PUBLIC))

    async def summarize_event_sources(self, **_):
        return [{"source": "chat", "event_count": len(self.rows)}]

    async def query_events(self, **_):
        return list(self.rows)

    async def fetch_events(self, ids):
        return [row for row in self.rows if row["event_id"] in ids]


async def history(store, category, content, ids, period, *, complete):
    return await store.upsert_candidate(
        candidate=L3Candidate(
            summary_type="temporal",
            summary_category=category,
            content=content,
            source_event_ids=ids,
        ),
        summary_overrides={
            "period_start": period[0],
            "period_end": period[1],
            "insight_metadata": {"complete_source_lineage": complete},
        },
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("local", [False, True])
async def test_temporal_wire_including_plugin_history_review_and_repair(tmp_path, local):
    rows = EvidenceRows()
    feedback = {"claim": DRAFT, "event_ids": ["public"], "reason": "Only the meeting was observed."}
    replies = [
        DRAFT,
        json.dumps({"unsupported_claims": [feedback]}),
        REPAIRED,
        '{"unsupported_claims": []}',
    ]
    async with summary_transport(local=local, replies=replies) as (pool, bodies):
        store = L3SummaryStore(
            db_path=str(tmp_path / "summary.db"),
            vector_enabled=False,
            scenario_llm_pool=pool,
            temporal_llm_min_event_count=1,
            temporal_summary_features_builder=lambda **kw: {
                "chat": {"summary_lines": [FEATURE + e["content"] for e in kw["events"]]}
            },
        )
        trusted = await history(store, "day", SAFE_HISTORY, ["public"], (0, 10), complete=True)
        await history(store, "hour", LEGACY, ["public"], (25, 45), complete=False)
        await history(store, "hour", BLOCKED_HISTORY, ["public", "hidden"], (45, 65), complete=True)
        await history(
            store, "hour", "unresolvable source summary", ["gone"], (65, 75), complete=True
        )
        summary = await store.generate_temporal_summary(
            l1_store=rows, summary_category="day", period_start=20, period_end=80
        )
        assert summary is not None
        reloaded = await store.get_summary_by_id(summary["summary_id"])
    assert len(bodies) == 4
    for body in bodies:
        assert PUBLIC in body
        assert FEATURE + PUBLIC in body
        for text in [PRIVATE, PROTECTED_PATH]:
            assert (text in body) == local
    for text in [LEGACY, BLOCKED_HISTORY, "unresolvable source summary"]:
        assert (text in bodies[0]) == local
    assert SAFE_HISTORY in bodies[0]
    assert DRAFT in bodies[2]
    assert REPAIRED in bodies[3]
    assert reloaded["insight_metadata"]["complete_source_lineage"] == (not local)
    assert trusted["summary_id"] in reloaded["insight_metadata"]["dependency_summary_ids"]
    if not local:
        assert reloaded["source_event_ids"] == ["public"]
        assert (
            reloaded["insight_metadata"]["evidence_selection"]["eligible_sample_event_count"] == 1
        )
        assert len(reloaded["insight_metadata"]["dependency_summary_ids"]) == 1
    assert PRIVATE in str(rows.rows)


async def generate(kind, store, rows):
    if kind == "temporal":
        return await store.generate_temporal_summary(
            l1_store=rows, summary_category="day", period_start=20, period_end=80
        )
    if kind == "topic":
        return await store.generate_thematic_summary(
            l1_store=rows, topic="reading club", min_source_count=1
        )
    l2 = SimpleNamespace(summary_sources_are_active=AsyncMock(return_value=True))
    ids = [row["event_id"] for row in rows.rows]
    fields = {
        "primary_topic_keys": [L2_LABEL],
        "primary_entity_ids": [L2_LABEL],
        "time_start": 10,
        "time_end": 80,
    }
    if kind == "episode":
        return await store.generate_episodic_summary(
            l1_store=rows,
            l2_store=l2,
            episode_event_ids=ids,
            episode={"episode_id": "ep", **fields},
        )
    members = [{"member_type": "event", "member_id": event_id} for event_id in ids]
    return await store.generate_experience_summary(
        l1_store=rows,
        l2_store=l2,
        experience_members=members,
        experience={
            "experience_id": "experience",
            "title": L2_LABEL,
            "user_note": L2_LABEL,
            **fields,
        },
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["topic", "episode", "experience"])
@pytest.mark.parametrize("local", [False, True])
async def test_summary_model_wire_and_stored_evidence(tmp_path, kind, local):
    rows = EvidenceRows()
    replies = [json.dumps({"content": DRAFT, "label": "Reading club"})] if kind == "episode" else []
    async with summary_transport(local=local, replies=replies) as (pool, bodies):
        store = L3SummaryStore(
            db_path=str(tmp_path / "summary.db"), vector_enabled=False, scenario_llm_pool=pool
        )
        summary = await generate(kind, store, rows)
        assert summary is not None
        reloaded = await store.get_summary_by_id(summary["summary_id"])
    assert len(bodies) == (2 if kind == "topic" else 1)
    if kind == "episode":
        assert reloaded["content"] == DRAFT
    for body in bodies:
        assert (PRIVATE in body) == local
        assert (PROTECTED_PATH in body) == local
    assert PUBLIC in bodies[0]
    if kind != "topic":
        assert (L2_LABEL in bodies[0]) == local
    assert set(reloaded["source_event_ids"]) == (
        {"public", "hidden", "blocked"} if local else {"public"}
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["temporal", "topic", "episode", "experience"])
async def test_cloud_skips_all_excluded_summary_evidence(tmp_path, kind):
    rows = EvidenceRows(private_only=True)
    async with summary_transport() as (pool, bodies):
        store = L3SummaryStore(
            db_path=str(tmp_path / "summary.db"),
            vector_enabled=False,
            scenario_llm_pool=pool,
            temporal_llm_min_event_count=1,
        )
        assert await generate(kind, store, rows) is None
    assert bodies == []
    assert len(rows.rows) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("raw_id", ["event-4111111111111111", "ep-4111111111111111-p16"])
async def test_cloud_governs_full_sources_and_plugin_output_and_keeps_storage_keys(tmp_path, raw_id):
    rows = EvidenceRows()
    rows.rows = [
        event(raw_id, PUBLIC),
        event("long", "forbidden prefix" + " x" * 4500 + " /private/project/.env" + " y" * 4500),
    ]
    async with summary_transport(replies=[DRAFT, '{"unsupported_claims": []}']) as (pool, bodies):
        resolves = []

        def resolve(scenario):
            resolves.append(scenario)
            return pool.get(scenario) if len(resolves) == 1 else None

        store = L3SummaryStore(
            db_path=str(tmp_path / "summary.db"),
            vector_enabled=False,
            scenario_llm_pool=SimpleNamespace(get=resolve),
            temporal_llm_min_event_count=1,
            temporal_summary_features_builder=lambda **_: {
                "chat": {"summary_lines": ["private plugin extract /private/project/.env"]},
            },
        )
        summary = await generate("temporal", store, rows)
        assert summary is not None
        reloaded = await store.get_summary_by_id(summary["summary_id"])
    assert len(resolves) == 1
    assert len(bodies) == 2
    aliases = set(re.findall(r"\bsource-[a-p]{64}\b", bodies[0]))
    assert len(aliases) == 1
    for body in bodies:
        assert PUBLIC in body
        assert aliases == set(re.findall(r"\bsource-[a-p]{64}\b", body))
        for text in [raw_id, "forbidden prefix", "private plugin extract"]:
            assert text not in body
    assert reloaded["source_event_ids"] == [raw_id]
    assert reloaded["insight_metadata"]["cited_event_ids"] == [raw_id]


@pytest.mark.asyncio
async def test_local_summary_using_unsampled_window_stats_cannot_be_inherited_by_cloud(tmp_path):
    rows = EvidenceRows()
    rows.rows = [event("public", PUBLIC)]
    rows.summarize_event_sources = AsyncMock(return_value=[{"source": "chat", "event_count": 1500}])
    db_path = str(tmp_path / "summary.db")
    local_store = L3SummaryStore(db_path=db_path, vector_enabled=False)
    previous = await local_store.generate_temporal_summary(
        l1_store=rows, summary_category="day", period_start=0, period_end=10
    )
    assert previous["source_event_ids"] == ["public"]
    assert previous["insight_metadata"]["complete_source_lineage"] is False
    assert previous["insight_metadata"]["evidence_selection"]["window_event_count"] == 1500

    async with summary_transport(replies=[DRAFT, '{"unsupported_claims": []}']) as (pool, bodies):
        cloud_store = L3SummaryStore(
            db_path=db_path,
            vector_enabled=False,
            scenario_llm_pool=pool,
            temporal_llm_min_event_count=1,
        )
        current = await generate("temporal", cloud_store, rows)
    assert current["insight_metadata"]["complete_source_lineage"] is True
    assert current["insight_metadata"]["dependency_summary_ids"] == []
    assert current["insight_metadata"]["evidence_selection"]["eligible_sample_event_count"] == 1
    assert len(bodies) == 2
    assert all(previous["summary_id"] not in body for body in bodies)
