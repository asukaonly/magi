"""Keep week and month counts and previews stable when originals move to archives."""
from dataclasses import replace
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.db.storage_proxy import EventRepositoryProxy
from magi.memory.archives.ports import ArchiveGovernanceUnavailable
from magi.memory.evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope, bind_retained_scope
from magi.memory.l1.overview_contracts import EventOverviewQuery
from magi.memory.personal_history import PersonalHistory
from magi.timeline.experiences.topic_offers import _sample
from magi.timeline.period_samples import period_samples
from magi.timeline.viewport_builder import TimelineViewportBuilder
from magi_plugin_sdk.storage import StorageOpen
from memory.l1.test_provider_search import ObservedProvider
from memory.test_durable_forgetting import _build_memory, _event

START = 1704067200.0
DAY = 86400


@pytest.fixture
async def owner(tmp_path):
    memory = _build_memory(tmp_path)
    provider = ObservedProvider(SimpleNamespace(l1_memory_db_path=tmp_path / "l1.db"))
    opened = await provider.open(StorageOpen(domain="memory_events", center_id="home", mode="runtime"))
    memory.l1.event_repository = EventRepositoryProxy(provider, opened)
    try:
        await memory.initialize(start_workers=False)
        yield PersonalHistory(memory, user_id="u1", client_id="local-owner"), provider, opened
    finally:
        await memory.shutdown()
        await provider.shutdown()


async def put(history, key, seconds, *, source="music", user="u1", weight=.8, content=None, **metadata):
    await history.memory.l1.store(replace(
        _event(key, content=content or key, timestamp=START + seconds, turn_id=key),
        source=source, user_id=user, importance_score=weight,
        metadata_json={"activity_snapshot": {"title": content or key}, **metadata},
    ))


async def retain(history, *keys, keep=False):
    rows = [await history.memory.l1.get_event(key) for key in keys]
    await history.memory._archive_l1_events(rows, archived_at=START + 400 * DAY)
    if not keep:
        for key in keys:
            await history.memory.l1.mark_deleted(key)


async def review(history, scale="week", *, l3=None):
    return await TimelineViewportBuilder(l1_store=history.memory.l1, l3_store=l3).build_viewport(
        scale=scale, start=START, end=START + (31 if scale == "month" else 7) * DAY,
        timezone="UTC", history=history,
    )


async def test_topic_slots_only_admit_authorized_active_originals(owner, monkeypatch):
    history, provider, opened = owner
    await put(history, "one", 11)
    await put(history, "two", 12)
    await put(history, "cutoff", 20, weight=1)
    assert {row["event_id"] for row in await _sample(history, START + 10, START + 20)} == {"one", "two"}

    for i in range(4):
        await put(history, f"other-{i}", 13, user="another", weight=1)
        await put(history, f"foreign-{i}", 14, memory_owner_user_id="another", weight=1)
        await put(history, f"retained-{i}", 15, weight=1)
    await retain(history, *(f"retained-{i}" for i in range(4)))
    monkeypatch.setattr(history.memory.archives, "history_revision", AsyncMock(
        side_effect=AssertionError("Read-only archives cannot contribute to a draft"),
    ))
    provider.calls.clear()
    assert {row["event_id"] for row in await _sample(history, START + 10, START + 20)} == {"one", "two"}
    assert [call.operation for call in provider.calls].count("read_event_overview") == 1

    history.memory.l1.event_repository = EventRepositoryProxy(
        provider, opened.model_copy(update={"capabilities": frozenset()}),
    )
    provider.calls.clear()
    assert {row["event_id"] for row in await _sample(history, START + 10, START + 20)} == {"one", "two"}
    assert "read_event_overview" not in {call.operation for call in provider.calls}


async def test_periods_merge_sources_before_preview_limit_and_use_fast_active_counts(owner):
    history, provider, opened = owner
    await put(history, "Morning song", 60)
    await put(history, "River crossing", 120, source="manual_entry", weight=.98)
    await put(history, "Bookshop", 180, source="browser", weight=.7)
    await put(history, "Train", 240, source="calendar", weight=.5)
    await put(history, "River reprise", 30 * DAY, source="manual_entry")
    await put(history, "Exclusive end", 31 * DAY)
    await put(history, "Before start", -1)
    before = await review(history, "month")
    assert before["summary"]["event_count"] == 5
    assert before["coverage"] == "complete"
    assert before["period_review"]["reading"]["detail"]["title"] == "River reprise"
    await retain(history, "River crossing", "Bookshop", "River reprise", "Exclusive end", "Before start")
    await retain(history, "Morning song", keep=True)
    provider.calls.clear()
    current = await review(history, "month")
    assert current == before
    operations = [call.operation for call in provider.calls]
    assert operations.count("read_event_overview") == 4
    assert "query_event_history" not in operations and "scan_event_history" not in operations
    week = await review(history)
    assert week["summary"]["event_count"] == 4
    assert week["period_review"]["reading"]["detail"]["title"] == "River crossing"
    assert "River crossing" in week["period_review"]["periods"][0]["summary"]

    history.memory.l1.event_repository = EventRepositoryProxy(
        provider, opened.model_copy(update={"capabilities": frozenset()}),
    )
    provider.calls.clear()
    assert await review(history, "month") == before
    assert "read_event_overview" not in {call.operation for call in provider.calls}


async def test_unreadable_active_masks_archive_and_all_scopes_apply_to_counts_and_summaries(owner):
    history, provider, _ = owner
    await put(history, "Masked", 100)
    await retain(history, "Masked", keep=True)
    with sqlite3.connect(provider.paths.l1_memory_db_path) as db:
        db.execute("UPDATE fact_events SET user_id='other' WHERE event_id='Masked'")
    await put(history, "Foreign metadata", 200, memory_owner_user_id="other")
    await put(history, "Wrong owner", 300, user="other")
    await put(history, "Retained local", 400, local_only=True)
    await put(history, "Archived", 500, source="journal")
    await put(history, "Active", 600)
    await put(history, "Future", 7 * DAY)
    await retain(history, "Retained local", "Archived", "Wrong owner")
    l3 = SimpleNamespace(list_summaries_by_category=AsyncMock(return_value=[{
        "summary_category": "day", "period_start": START, "period_end": START + DAY,
        "content": "Unreadable summary", "source_event_ids": ["Masked"],
    }, {
        "summary_category": "day", "period_start": START, "period_end": START + DAY,
        "content": "Future source", "source_event_ids": ["Active", "Future"],
    }]))
    owner_page = await review(history, l3=l3)
    assert owner_page["summary"]["event_count"] == 3
    assert all(text not in json.dumps(owner_page) for text in (
        "Unreadable summary", "Foreign metadata", "Masked", "Wrong owner", "Future source",
    ))
    paired = PersonalHistory(history.memory, user_id="u1", client_id="paired")
    paired_page = await review(paired)
    assert paired_page["summary"]["event_count"] == 2
    assert "Retained local" not in json.dumps(paired_page)
    with bind_retained_scope(RetainedSourceScope(("journal",), lambda row: row["source"] == "journal")):
        filtered = await review(history)
        assert filtered["summary"]["event_count"] == 1
        assert filtered["source_mix"][0]["source_type"] == "journal"
    await history.memory.forget_source_event("Archived")
    assert (await review(history))["summary"]["event_count"] == 2


async def test_aggregate_and_scanned_filters_agree_on_literal_unicode_and_wildcards(owner):
    history, _, _ = owner
    for key, value in (("active", "Straße 20%_"), ("saved", "STRASSE 20%_"), ("wrong", "Strasse 200x")):
        await put(history, key, 10, content=value)
    await retain(history, "saved")
    spec = EventOverviewQuery(
        (START, START + DAY), tuple(USER_VISIBLE_L1_RETRIEVAL_SCOPES),
        term_groups=(("strasse",), ("missing", "20%_")),
    )
    for who in (history, PersonalHistory(history.memory, user_id="u1", client_id="paired")):
        page = await period_samples(history.memory.l1, who, spec, cutoff=START + DAY, timezone="UTC")
        assert not page.partial
        assert sum(row.count for row in page.counts) == 2
        assert [row.event_id for row in page.previews] == ["active", "saved"]


async def test_archive_failure_keeps_verified_active_activity_and_signals_partial_coverage(owner, monkeypatch):
    history, _, _ = owner
    await put(history, "Active", 100)
    await put(history, "Saved", 200)
    await retain(history, "Saved")
    assert (await review(history))["summary"]["event_count"] == 2
    monkeypatch.setattr(history.memory.archives, "search", AsyncMock(side_effect=ArchiveGovernanceUnavailable))
    for who in (history, PersonalHistory(history.memory, user_id="u1", client_id="paired")):
        page = await review(who)
        assert page["coverage"] == "partial"
        assert page["summary"]["event_count"] == 1
        assert page["period_review"]["reading"]["detail"]["title"] == "Active"
        assert "Saved" not in json.dumps(page)


async def test_summary_lineage_uses_bounded_reads_and_requires_every_original(owner, monkeypatch):
    history, _, _ = owner
    ids = [f"r-{i}" for i in range(103)]
    originals = AsyncMock(side_effect=lambda batch, **_kw: [
        {"event_id": key, "correction_status": "uncorrected", "timestamp": START}
        for key in batch if key != "r-102"
    ])
    monkeypatch.setattr(history, "originals", originals)
    visible = {"source_event_ids": ids[:101]}
    rows = await history.derivatives([visible, {"source_event_ids": ids}])
    assert rows == [visible]
    assert [len(call.args[0]) for call in originals.await_args_list] == [100, 3]
    assert all(call.kwargs["include_archived"] for call in originals.await_args_list)
