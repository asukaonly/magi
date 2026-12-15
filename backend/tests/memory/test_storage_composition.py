"""The coordinator uses supplied query owners without selecting local adapters."""

from unittest.mock import AsyncMock, Mock

from magi.memory.unified_store import UnifiedMemoryStore


async def test_memory_coordinator_uses_injected_owners(tmp_path):
    indexes = Mock()
    assets = Mock(is_visible_reference=AsyncMock(return_value=True))
    mood = Mock(list_aggregates=AsyncMock(return_value=[]))
    archives = Mock(search=AsyncMock(return_value={"test": "archive-result"}))
    memory = UnifiedMemoryStore(
        persist_dir=str(tmp_path), enable_l0=False, enable_l1=False, enable_l2=False,
        enable_l3=False, enable_l4=False,
        vector_index_factory=indexes, asset_references=assets,
        daily_mood=mood, archive_repository=archives,
    )
    assert memory.vector_indexes is indexes
    assert memory.asset_references is assets
    assert memory.daily_mood is mood
    visible_to_caller = Mock(return_value=True)
    result = await memory.archives.search(query="retained", event_ids=("event",), accept_l1=visible_to_caller)
    assert result == {"test": "archive-result"}
    archives.search.assert_awaited_once_with(
        query="retained",
        limit=20,
        offset=0,
        event_ids=("event",),
        start_time=None,
        end_time=None,
        layer=None,
        source_filters=None,
        accept_l1=visible_to_caller,
        match_l1_text=None,
        scan=None,
        owner_history=None,
    )
    assert not list(tmp_path.rglob("*.db"))


async def test_retention_commits_to_the_selected_archive_owner(tmp_path):
    archives = Mock(write_events=AsyncMock(), write_summaries=AsyncMock())
    memory = UnifiedMemoryStore(
        persist_dir=str(tmp_path), enable_l0=False, enable_l1=False, enable_l2=False,
        enable_l3=False, enable_l4=False,
        vector_index_factory=Mock(), asset_references=Mock(), daily_mood=Mock(), archive_repository=archives,
    )
    event = {"event_id": "original", "timestamp": 0}
    summary = {"summary": {"summary_id": "summary"}}
    await memory._archive_l1_event(event, archived_at=1)
    await memory._archive_l3_summary(summary, archived_at=2)
    archives.write_events.assert_awaited_once_with([event], archived_at=1, vectors=None)
    archives.write_summaries.assert_awaited_once_with([summary], archived_at=2)
    assert not list(tmp_path.rglob("*.db"))
