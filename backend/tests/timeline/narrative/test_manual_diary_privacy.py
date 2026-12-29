"""Follow an author's model-use choice through the public API, L1 and the diary."""

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from _shared.memory_model_transport import summary_transport
from magi.api.routers.memory import manual_entries_routes as routes
from magi.api.routers.memory.router import memory_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.memory.manual_entries import ManualEntryAssetStore, ManualEntryL1Projector, ManualEntryStore
from magi.memory.manual_entries.source_forgetting import ManualEntrySourceForgetOwner
from magi.memory.manual_entries.workflow import ManualEntryCleanupError, ManualEntryWorkflow
from magi.scheduler.contracts import ScheduledExecutionContext, ScheduledTargetType
from magi.timeline.lifecycle import TimelineSchedulersModule

from .helpers import DAY, WINDOW, Recorder, add_episode, add_event, diary, viewport

PATH = "/api/memory/manual-entries"
CREATE = {"entry_id": "me-private-note", "body": "蓝色手套", "event_at": WINDOW.period_start + 100}
NOTE = PATH + "/" + CREATE["entry_id"]


@pytest_asyncio.fixture
async def client(store, tmp_path, monkeypatch):
    memory, _ = store
    notes = ManualEntryStore(db_path=memory.memory_db_path)
    memory.register_source_forget_owner("manual_entry", ManualEntrySourceForgetOwner(store=notes))
    assets = ManualEntryAssetStore(media_root=tmp_path / "media")
    projector = ManualEntryL1Projector(memory=memory)
    monkeypatch.setattr(routes.dependencies, "_resolve_unified_memory", lambda: memory)
    monkeypatch.setattr(routes, "_resolve_stores", lambda: (notes, assets, projector, None, None, memory))
    app = FastAPI()
    app.include_router(_build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]), prefix="/api/memory")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
        yield api


async def test_create_retry_and_unrelated_edit_preserve_exclusion(client, store):
    memory, _ = store
    payload = {**CREATE, "exclude_from_llm": True}
    saved = (await client.post(PATH, json=payload)).raise_for_status().json()
    assert saved["exclude_from_llm"] is True
    assert (await client.post(PATH, json=payload)).json()["l1_event_id"] == saved["l1_event_id"]
    assert (await client.post(PATH, json=CREATE)).status_code == 409
    edited = (await client.patch(NOTE, json={
        "expected_revision": saved["revision"], "body": "改过的笔记",
    })).raise_for_status().json()
    assert edited["exclude_from_llm"] is True
    original = await memory.l1.get_active_event(edited["l1_event_id"])
    assert original["metadata_json"]["manual_entry"]["exclude_from_llm"] is True
    assert original["cognition_eligible"] is False
    assert (await client.get(NOTE)).json()["body"] == "改过的笔记"


@pytest.mark.parametrize("local", [False, True])
async def test_exclusion_only_edit_retracts_previous_diary_and_prevents_redispatch(client, store, local, tmp_path):
    memory, timeline = store
    saved = (await client.post(PATH, json=CREATE)).raise_for_status().json()
    assert saved["exclude_from_llm"] is False
    await add_episode(memory, "before", saved["l1_event_id"])
    async with summary_transport(local=local, replies=['{"essence_prose":"蓝色手套"}']) as (pool, bodies):
        context = MagicMock()
        context.runtime_commands.full_clear_recovery_pending = False
        context.memory.unified_memory = memory
        context.llm.scenario_llm_pool = pool
        scheduler = context.scheduler.scheduler_service
        scheduler.schedule_interval = AsyncMock()
        await TimelineSchedulersModule(context).init()
        handlers = dict(call.args for call in scheduler.register_handler.call_args_list)
        handler = handlers[ScheduledTargetType.TIMELINE_DIARY_NARRATIVE]
        tick = ScheduledExecutionContext(
            schedule=MagicMock(target_payload={}), target_state=MagicMock(),
            triggered_at=WINDOW.period_end + 60, runtime_dir=tmp_path,
        )
        assert (await handler(tick)).success
        assert len(bodies) == 1 and "蓝色手套" in bodies[0]
        assert (await viewport(timeline))["overview"]["essence_prose"] == "蓝色手套"
        restrict = {"expected_revision": saved["revision"], "exclude_from_llm": True}
        private = (await client.patch(NOTE, json=restrict)).raise_for_status().json()
        assert private["exclude_from_llm"] is True
        assert private["revision"] != saved["revision"]
        assert private["l1_event_id"] != saved["l1_event_id"]
        assert (await client.patch(NOTE, json=restrict)).json()["l1_event_id"] == private["l1_event_id"]
        assert (await client.patch(NOTE, json={**restrict, "exclude_from_llm": False})).status_code == 409
        assert await memory.l1.get_active_event(saved["l1_event_id"]) is None
        assert (await viewport(timeline))["overview"]["day_summary"]["status"] == "unavailable"
        assert (await client.get(NOTE)).json()["body"] == "蓝色手套"
        await add_episode(memory, "after", private["l1_event_id"])
        tick.manual = True
        rerun = await handler(tick)
        assert rerun.success and rerun.stats["episode_count"] == 0
        assert len(bodies) == 1
        assert (await viewport(timeline))["overview"]["day_summary"]["status"] == "unavailable"


async def test_exclusion_requires_a_boolean_and_an_explicit_current_revision_to_restore(client, store):
    memory, _ = store
    assert (await client.post(PATH, json={**CREATE, "exclude_from_llm": "false"})).status_code == 422
    private = (await client.post(PATH, json={**CREATE, "exclude_from_llm": True})).raise_for_status().json()
    assert (await client.patch(NOTE, json={"exclude_from_llm": False})).status_code == 428
    assert (await client.patch(NOTE, json={
        "expected_revision": private["revision"], "exclude_from_llm": "false",
    })).status_code == 422
    restored = (await client.patch(NOTE, json={
        "expected_revision": private["revision"], "exclude_from_llm": False,
    })).raise_for_status().json()
    assert restored["exclude_from_llm"] is False
    assert restored["l1_event_id"] != private["l1_event_id"]
    assert (await memory.l1.get_active_event(restored["l1_event_id"]))["cognition_eligible"] is True


@pytest.mark.parametrize("action", ["exclude", "delete"])
async def test_pending_withdrawal_hides_existing_diary_even_if_cleanup_fails(client, store, monkeypatch, action):
    memory, timeline = store
    saved = (await client.post(PATH, json=CREATE)).raise_for_status().json()
    await add_episode(memory, "note", saved["l1_event_id"])
    await add_episode(memory, "other", await add_event(memory, "walk", "公园散步"))
    job = diary(memory, Recorder())
    await job.generate_for_window(**DAY)
    assert CREATE["body"] in (await viewport(timeline))["overview"]["essence_prose"]
    assert CREATE["body"] in (await memory.l2.get_episode(episode_id="other"))["slice_narrative"]

    async def fail(*args, **kwargs):
        raise ManualEntryCleanupError("Simulated interruption")

    patch = {"expected_revision": saved["revision"], "exclude_from_llm": True}
    with monkeypatch.context() as fault:
        if action == "exclude":
            fault.setattr(ManualEntryL1Projector, "project_current_guarded", fail)
            response = await client.patch(NOTE, json=patch)
        else:
            fault.setattr(ManualEntryWorkflow, "forget_owned_projections", fail)
            response = await client.delete(NOTE)
    assert response.status_code == 503
    assert await memory.l1.get_active_event(saved["l1_event_id"]) is not None
    assert (await viewport(timeline))["overview"]["day_summary"]["status"] == "unavailable"
    assert not (await memory.l2.get_episode(episode_id="other"))["slice_narrative"]

    await job.generate_for_window(**DAY)
    assert (await viewport(timeline))["overview"]["essence_prose"] == "公园散步"
    if action == "exclude":
        assert (await client.patch(NOTE, json=patch)).raise_for_status().json()["exclude_from_llm"] is True
    else:
        (await client.delete(NOTE)).raise_for_status()
    assert await memory.l1.get_active_event(saved["l1_event_id"]) is None
    assert (await viewport(timeline))["overview"]["essence_prose"] == "公园散步"


async def test_withdrawal_between_validation_and_diary_transaction_cancels_publication(client, store, monkeypatch):
    memory, timeline = store
    saved = (await client.post(PATH, json=CREATE)).raise_for_status().json()
    await add_episode(memory, "note", saved["l1_event_id"])
    notes = ManualEntryStore(db_path=memory.memory_db_path)
    original = memory.l3.upsert_candidate

    async def withdraw(**kwargs):
        assert await notes.request_delete(saved["entry_id"], requested_at=WINDOW.period_end)
        return await original(**kwargs)

    monkeypatch.setattr(memory.l3, "upsert_candidate", withdraw)
    result = await diary(memory, Recorder()).generate_for_window(**DAY)
    assert result.essence_prose_chars == result.slices_written == 0
    assert (await viewport(timeline))["overview"]["day_summary"]["status"] == "unavailable"
    assert not (await memory.l2.get_episode(episode_id="note"))["slice_narrative"]
