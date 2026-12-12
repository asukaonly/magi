"""Coverage is accepted with durable receipts, never with fetch or staging alone."""
import pytest
from magi_plugin_sdk import PluginConnection, SourceChange, SourceChangeBatch, SourceCoverage
from magi.awareness.source_store import SourceStore


@pytest.mark.asyncio
async def test_coverage_waits_for_receipts_and_survives_restart(tmp_path):
    store = SourceStore(tmp_path / "sources.db")
    connection = PluginConnection(connection_id="a", plugin_id="mail", display_name="a", enabled=True)
    checkpoint = await store.checkpoint(connection, "mail", "mail")
    change = SourceChange(object_id="one", version="one")
    coverage = SourceCoverage(checked_at=100, completeness="complete")
    batch = await store.stage_batch(connection, checkpoint, SourceChangeBatch(changes=[change], coverage=coverage))
    assert await store.coverage(connection, "mail") is None
    with pytest.raises(RuntimeError, match="unconfirmed"):
        await store.accept_batch(connection, batch)
    assert await store.coverage(connection, "mail") is None
    await store.record_receipt(batch, change, event_id="event", outcome="persisted")
    accepted = await store.accept_batch(connection, batch)
    reopened = await SourceStore(store.db_path).checkpoint(connection, "mail", "mail")
    assert accepted.imported == 1 and reopened.imported == 0
    assert accepted == reopened and hash(accepted) == hash(reopened)
    assert await SourceStore(store.db_path).coverage(connection, "mail") == coverage


@pytest.mark.asyncio
async def test_empty_check_advances_freshness_partial_page_invalidates_and_clear_erases(tmp_path):
    store = SourceStore(tmp_path / "sources.db")
    connection = PluginConnection(connection_id="a", plugin_id="mail", display_name="a", enabled=True)
    for checked_at, complete in [(100, True), (200, True), (300, False)]:
        checkpoint = await store.checkpoint(connection, "mail", "mail")
        coverage = SourceCoverage(checked_at=checked_at, completeness="complete" if complete else "partial")
        pending = await store.stage_batch(connection, checkpoint, SourceChangeBatch(
            next_cursor=str(checked_at), complete=complete, coverage=coverage,
        ))
        await store.accept_batch(connection, pending)
        assert await store.coverage(connection, "mail") == coverage
    await store.clear_user_content()
    assert await store.coverage(connection, "mail") is None


@pytest.mark.asyncio
async def test_governed_skip_is_not_complete_local_coverage(tmp_path):
    store = SourceStore(tmp_path / "sources.db")
    connection = PluginConnection(connection_id="a", plugin_id="mail", display_name="a", enabled=True)
    checkpoint = await store.checkpoint(connection, "mail", "mail")
    change = SourceChange(object_id="forgotten", version="one")
    pending = await store.stage_batch(connection, checkpoint, SourceChangeBatch(
        changes=[change], coverage=SourceCoverage(checked_at=100, completeness="complete"),
    ))
    await store.record_receipt(pending, change, event_id="event", outcome="governed_skip")
    await store.accept_batch(connection, pending)
    coverage = await store.coverage(connection, "mail")
    assert coverage.completeness == "partial"
    assert "governed_omissions" in coverage.gaps


@pytest.mark.asyncio
async def test_gap_intersection_survives_success_restart_and_other_grants(tmp_path):
    from magi_plugin_sdk.runtime import SourceCoverageScope
    from magi.awareness.coverage_windows import coverage_reports

    store = SourceStore(tmp_path / "sources.db")
    owner = PluginConnection(connection_id="a", plugin_id="mail", display_name="same", enabled=True)
    other = owner.model_copy(update={"connection_id": "b"})

    async def record(connection, start, end, kind="complete", query="", checked=200):
        point = await store.checkpoint(connection, "mail", "mail")
        batch = SourceChangeBatch(coverage=SourceCoverage(
            scope=SourceCoverageScope(start=start, end=end, query=query),
            checked_at=checked, completeness=kind,
        ))
        pending = await store.stage_batch(connection, point, batch)
        await store.accept_batch(connection, pending)

    async def read(**kwargs):
        results = await coverage_reports(store.db_path, {("a", "mail"): owner.revision}, **kwargs)
        return results[("a", "mail")]

    await record(owner, 0, 10, "partial")
    await record(owner, 10, 11)
    await record(other, 0, 10)
    await record(owner, 0, 10, query="narrow")
    await record(owner, 0, 10, checked=100)
    store = SourceStore(store.db_path)
    assert (await read())["first_gap"] == {"start": 0, "end": 10}
    assert (await read(start=10))["gap_count"] == 0
    await record(owner, 0, 5)
    assert (await read())["first_gap"] == {"start": 5, "end": 10}
    await record(owner, 7, 8)
    assert (await read())["gap_count"] == 2
    await record(owner, 5, 10)
    assert (await read())["gap_count"] == 0
    await record(owner, 1, 10, "unknown")
    await store.clear_user_content(connection_id="a")
    assert (await read())["latest"] == "unknown"
    assert (await read())["gap_count"] == 0
