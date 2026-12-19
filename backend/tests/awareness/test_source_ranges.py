"""Range enforcement at authorization and journal admission."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from magi_plugin_sdk.runtime import SourceChange, SourceChangeBatch
from magi_plugin_sdk.sources import declared_backfill_scopes

from magi.awareness.source_ranges import check_backfill, check_source_scope, freeze_backfill


def test_backfill_uses_confirmed_day_not_last_observation():
    zone = ZoneInfo("Asia/Shanghai")
    at = datetime(2026, 12, 12, 14, tzinfo=zone).timestamp()
    plan = freeze_backfill({"backfill_scope": "last_7_days", "backfill_days": 365},
                           confirmed_at=at, revision=7, timezone_id=zone.key)
    assert plan["start_ts"] == datetime(2026, 12, 6, tzinfo=zone).timestamp()
    assert plan["end_ts"] == at
    assert plan["backfill_days"] == 7
    for when in (None, at - 68 * 86400, at):
        change = SourceChange(object_id="sample", version="v1", occurred_at=when)
        with pytest.raises(PermissionError):
            check_backfill(SourceChangeBatch(changes=[change]), plan, "chrome_history")
    assert declared_backfill_scopes({}) == ()
    assert declared_backfill_scopes({"backfill_scopes": ["custom", "other", "custom"]}) == ("custom",)


def test_custom_history_uses_local_calendar_boundaries_and_overlap():
    request = {"backfill_scope": "custom", "backfill_start_date": "2026-03-08", "backfill_end_date": "2026-03-08"}
    plan = freeze_backfill(request, confirmed_at=100, revision=2, timezone_id="America/New_York")
    assert plan["end_ts"] - plan["start_ts"] == 23 * 3600
    start = plan["start_ts"]
    item = SourceChange(object_id="r", version="v1", occurred_at=start - 1, payload={"end_time": start + 60})
    batch = SourceChangeBatch(changes=[item])
    check_backfill(batch, plan, "calendar")
    with pytest.raises(PermissionError):
        check_backfill(batch, plan, "notes")
    check_backfill(SourceChangeBatch(changes=[item.model_copy(update={"occurred_at": start})]), plan, "notes")


@pytest.mark.parametrize(("source_type", "settings", "selected", "other"), [
    ("calendar", {"selected_calendar_ids": ["work"]}, {"calendar_id": "work"}, {"calendar_id": "home"}),
    ("browser_history", {"profile": "work"},
        {"profile": "work", "visit_time": 100, "url": "https://example.org"},
        {"profile": "home", "visit_time": 100, "url": "https://example.org"}),
    ("git_activity", {"repos": ["/work"]}, {"repo_path": "/work"}, {"repo_path": "/work/subrepo"}),
    ("photo_library_directory", {"source_paths": ["/work"]},
        {"member_paths": ["/work/image.jpg"]}, {"member_paths": ["/work/../home/image.jpg"]}),
])
def test_selection_rejects_unverified_or_outside_identities(source_type, settings, selected, other):
    change = SourceChange(object_id="x", version="1", occurred_at=100, payload=selected)
    check_source_scope(source_type, settings, [change])
    for bad in [({"url": "https://example.org"} if source_type == "browser_history" else {}), other]:
        with pytest.raises(PermissionError):
            check_source_scope(source_type, settings, [change, change.model_copy(update={"payload": bad})])


def test_browser_root_and_photo_representatives_are_bound_to_the_grant():
    with pytest.raises(PermissionError):
        check_source_scope("calendar", {"selected_calendar_ids": []}, [])
    with pytest.raises(PermissionError):
        check_source_scope("browser_history", {"source_path": "/one"}, [
            SourceChange(object_id="x", version="1", occurred_at=100, payload={
                "url": "https://example.org", "profile": "Default", "profile_key": "another", "visit_time": 100,
            }),
        ])
    change = SourceChange(object_id="x", version="1", occurred_at=10, payload={
        "member_paths": ["/work/image.jpg"], "first_capture_ts": 10, "last_capture_ts": 10,
        "capture_time_source": "exif", "representative_photos": [{"path": "/work/image.jpg"}],
    })
    settings = {"source_paths": ["/work"]}
    check_source_scope("photo_library_directory", settings, [change], bounded=True)
    for bad in [{"last_capture_ts": 20}, {"capture_time_source": "modified"},
                {"representative_photos": [{"path": "/personal/image.jpg"}]}]:
        with pytest.raises(PermissionError):
            check_source_scope("photo_library_directory", settings, [
                change.model_copy(update={"payload": {**change.payload, **bad}}),
            ], bounded=True)


@pytest.mark.parametrize("repo", ["/device/work", r"D:\work\project"])
def test_paired_git_requires_canonical_device_paths_and_honors_center_selection(repo):
    change = SourceChange(object_id="commit", version="v1", occurred_at=100, payload={"repo_path": repo})
    with pytest.raises(PermissionError):
        check_source_scope("git_activity", {"repos": []}, [change])
    for settings in ({}, {"repos": []}, {"repos": [repo]}):
        check_source_scope("git_activity", settings, [change], paired_collector=True)
    for settings in ({"repos": ["/device/other"]}, {"repos": None}, {"repos": [""]}):
        with pytest.raises(PermissionError):
            check_source_scope("git_activity", settings, [change], paired_collector=True)
    for invalid in ("", "repo", "/device/../private", None):
        with pytest.raises(PermissionError):
            check_source_scope("git_activity", {}, [
                change.model_copy(update={"payload": {"repo_path": invalid}})
            ], paired_collector=True)
    with pytest.raises(PermissionError):
        check_source_scope("photo_library_directory", {"source_paths": []}, [], paired_collector=True)


@pytest.mark.asyncio
async def test_only_verified_device_can_stage_or_retry_git_without_center_repositories(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from magi_plugin_sdk import SourceSpec
    from magi_plugin_sdk.runtime import PluginConnection
    from magi.awareness.scheduler_contrib import SourceSchedulerContrib
    from magi.core.device_models import CollectionCapability

    capability = CollectionCapability.model_validate({
        "capability_id": "git_activity.observe", "protocol": "source.change.v1",
        "schema_id": "git_activity.session", "schema_version": 1, "direction": "observe",
        "supports_resources": False, "payload_schema": {"type": "object", "required": ["repo_path"]},
    })
    owner = PluginConnection(
        connection_id="account", plugin_id="git-activity", display_name="Git", enabled=True,
        settings={"sources": {"git_activity": {"enabled": True, "repos": []}}},
    )
    spec = SourceSpec(source_id="timeline.git_activity", display_name="Git",
                      metadata={"remote_collection": capability.model_dump()})
    source = SimpleNamespace(connection=owner, source_id=spec.source_id)
    registry = Mock()
    registry.resolve_source.return_value = (owner.plugin_id, source.source_id, source, spec)
    manager = Mock()
    binding = manager.connection_store.collector_binding
    binding.return_value = "paired"
    manager.get_package.return_value.manifest.version = "1.0.0"
    scheduler = Mock()
    scheduler.get_target_state = AsyncMock(return_value=SimpleNamespace(last_success_at=None))
    contrib = SourceSchedulerContrib(
        scheduler_service=scheduler, source_registry=registry, plugin_manager=manager,
        runtime_paths=SimpleNamespace(runtime_dir=tmp_path), get_config=lambda: None,
        ingestion_gateway=AsyncMock(),
    )
    # Keep one real journal page pending to verify scope enforcement on replay.
    contrib._source_ingestor.blocked_changes = AsyncMock(return_value=set())
    contrib._source_ingestor.ingest = AsyncMock(return_value=SimpleNamespace(
        imported=1, excluded=0, cursor=None,
    ))
    change = SourceChange(object_id="commit", version="v1", occurred_at=100, payload={"repo_path": "/device/repo"})
    request = dict(connection_id="account", source_type="git_activity",
                   capability=capability.identity(), change=change)
    # A still-loaded source must respect the live connection, even for the correct device.
    manager.connection_store.get.return_value = owner.model_copy(update={"enabled": False})
    with pytest.raises(PermissionError, match="not enabled"):
        await contrib.ingest_collector_change(client_id="paired", **request)
    manager.connection_store.get.return_value = owner
    with pytest.raises(PermissionError, match="no longer owns"):
        await contrib.ingest_collector_change(client_id="other", **request)
    with pytest.raises(PermissionError):
        await contrib._run_source_sync(
            schedule_id="collector", target_key="fake", source_type="git_activity",
            manual=False, target_state=SimpleNamespace(last_success_at=None),
            sync_payload={"connection_id": "account", "connection_revision": owner.revision,
                          "collector_client_id": "paired", "source_change": change.model_dump()},
        )
    contrib._source_ingestor.ingest.assert_not_awaited()
    await contrib.ingest_collector_change(client_id="paired", **request)
    contrib._source_ingestor.ingest.assert_awaited_once()
    owner.settings["sources"]["git_activity"]["repos"] = ["/device/other"]
    with pytest.raises(PermissionError, match="outside"):
        await contrib.ingest_collector_change(client_id="paired", **request)
    owner.settings["sources"]["git_activity"]["repos"] = []
    binding.side_effect = ["paired", "paired", None]
    with pytest.raises(PermissionError, match="bound collector"):
        await contrib.ingest_collector_change(client_id="paired", **request)
    contrib._source_ingestor.ingest.assert_awaited_once()


@pytest.mark.parametrize("field", ["url", "time"])
def test_unverifiable_visits_stop_before_persistent_queue(field):
    from magi.awareness.source_ranges import check_source_scope
    change = SourceChange(
        object_id="visit", version="v", occurred_at=None if field == "time" else 200,
        payload={"profile": "Default", "title": "private-marker", "url": "" if field == "url" else "https://a.test"},
    )
    with pytest.raises(ValueError, match="Source omitted") as failure:
        check_source_scope("browser_history", {}, [change])
    assert "private-marker" not in str(failure.value)


def test_source_deletion_cannot_smuggle_content_into_push_queue():
    from magi.awareness.source_ranges import check_source_scope
    with pytest.raises(ValueError, match="cannot contain"):
        check_source_scope("notes", {}, [
            SourceChange(object_id="object", version="v", operation="delete", payload={"text": "private-marker"}),
        ])
