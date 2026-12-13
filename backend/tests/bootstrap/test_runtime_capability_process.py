"""Exercise the real runtime in an isolated process and data directory."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import time


_RUNTIME_PROBE = r'''
import os
import sys
os.environ['MAGI_HOME'] = sys.argv[1]
import asyncio
import httpx
from magi.bootstrap.backend import initialize_base_runtime, initialize_agent_runtime, shutdown_agent_runtime
from magi.core.container import get_container, wire_container
from magi.config import get_config, save_config, reload_config
from magi.config.models import LLMProviderSettings, LLMSelectionSettings
from magi.api.services.runtime_status_service import get_runtime_system_status
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.provider import get_hybrid_retrieval_service
from magi.transport.http_app import create_transport_app

async def main():
    wire_container()
    config = get_config()
    without_l2 = sys.argv[2:] == ["without-l2"]
    config.agent.memory.l2.enabled = not without_l2
    for layer in (config.agent.memory.l1, config.agent.memory.l2, config.agent.memory.l3, config.agent.memory.l4):
        layer.vectors_enabled = False
    assert save_config({"agent.memory": config.agent.memory.model_dump(mode="json")})
    reload_config()
    await initialize_base_runtime()
    app = create_transport_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://isolated') as client:
        response = await client.get('/api/config/')
        assert response.status_code == 200, response.text[:100]
    try:
        await initialize_agent_runtime()
        context = get_container().runtime_bootstrap_context()
        store, chat, bus = context.memory.unified_memory, context.chat.store, context.message_bus.message_bus
        assert store is not None
        if without_l2:
            assert store.l2 is None and store.l2_pipeline is None
        else:
            assert not store.l2_pipeline.is_running
        assert (await get_runtime_system_status(app))['storage_ready']
        from magi.memory.event_contracts import MemoryEvent, MemoryDomain, IngestTarget, TomDepth, RetentionClass
        import time
        event = MemoryEvent(
            event_id="isolated-source-event", correlation_id="isolated-source", timestamp=time.time(),
            created_at=time.time(), event_type="SOURCE_EVENT", source="isolated-source", source_item_id="1",
            memory_domain=MemoryDomain.EXTERNAL_ACTIVITY, ingest_target=IngestTarget.L1_ONLY,
            cognition_eligible=False, tom_depth=TomDepth.NONE, retention_class=RetentionClass.COMPRESSIBLE,
            session_id=None, turn_id=None, user_id=CANONICAL_LOCAL_USER, task_id=None, content="Isolated raw source record",
            author_type="source", content_type="observation", importance_score=0.5, level=20,
        )
        ingested = await store.ingest_event(event)
        assert ingested["l1_written"]
        assert (await store.l1.get_memory_event(event.event_id)).content == event.content
        local_search = get_hybrid_retrieval_service()

        async def check_keyword_search():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://isolated",
                headers={"x-magi-client-id": "local-owner"},
            ) as client:
                response = await client.post("/api/memory/search", json={"query": "Isolated"})
                assert response.status_code == 200, response.text[:300]
                assert event.event_id in {row["event_id"] for row in response.json()["l1_events"]}, response.text[:2000]

        await check_keyword_search()
        scheduler = context.scheduler.scheduler_service
        schedule = await scheduler.get_schedule("timeline_organization")
        if without_l2:
            assert schedule is None
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://isolated",
                headers={"x-magi-client-id": "local-owner"},
            ) as client:
                assert (await client.get("/api/timeline/organization")).status_code == 503
                found = (await client.post("/api/timeline/find", json={"query": "Isolated"})).json()
                assert [row["event_id"] for row in found["events"]] == [event.event_id]
            return
        assert schedule and await scheduler.get_schedule_availability(schedule) == "enabled"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://isolated",
            headers={"x-magi-client-id": "local-owner"},
        ) as client:
            url = "/api/timeline/organization"
            pending = (await client.get(url)).json()
            assert pending["status"] == "running" and pending["pending"] > 0, pending
            assert (await scheduler.execute_schedule(schedule.schedule_id)).success
            complete = (await client.get(url)).json()
            assert complete["status"] == "ready" and complete["updated_at"] and not complete["pending"], complete
        provider = LLMProviderSettings(provider_type='openai', display_name='Isolated')
        provider.api_key = 'test-only'
        provider.services.chat.api_key = 'test-only'
        provider.base_url = provider.services.chat.base_url = 'http://127.0.0.1:9/v1'
        config.llm.timeout = 1
        config.llm.providers['isolated'] = provider
        config.llm.selections['core'] = LLMSelectionSettings(provider_id='isolated', model='gpt-4o-mini')
        for expected in (True, False, True):
            config.llm.providers['isolated'].enabled = expected
            assert save_config({"llm.providers": {k:v.model_dump(mode="json") for k,v in config.llm.providers.items()}, "llm.selections": {k:v.model_dump(mode="json") for k,v in config.llm.selections.items()}})
            reload_config()
            await asyncio.wait_for(initialize_agent_runtime(), 20)
            status = await get_runtime_system_status(app)
            failed = {k: v for k,v in status['capabilities'].items() if v['state']=='failed'}
            print('ROUNDTRIP', expected, status['runtime_ready'], failed, flush=True)
            assert not failed, failed
            assert status['runtime_ready'] == expected, status
            assert context.memory.unified_memory is store
            assert context.chat.store is chat and context.message_bus.message_bus is bus
            assert store.l2_pipeline.is_running == expected
            assert await scheduler.get_schedule_availability(schedule) == "enabled"
            assert (get_hybrid_retrieval_service() is local_search) == (not expected)
            if not expected:
                await check_keyword_search()
            assert (await store.l1.get_memory_event(event.event_id)).content == event.content
    finally:
        await shutdown_agent_runtime(strict=True)
asyncio.run(main())
'''


_DEADLINE_PROBE = r'''
import asyncio
from datetime import datetime, timezone
import os
import sys

os.environ["MAGI_HOME"] = sys.argv[1]
from magi.bootstrap.backend import initialize_agent_runtime, initialize_base_runtime, shutdown_agent_runtime
from magi.config import get_config, save_config, reload_config
from magi.config.models import LLMProviderSettings, LLMSelectionSettings
from magi.core.container import get_container, wire_container
from magi.scheduler.contracts import interval_cadence_hash

async def main():
    phase, timestamp = sys.argv[2], float(sys.argv[3])
    wire_container()
    config = get_config()
    for layer in (config.agent.memory.l1, config.agent.memory.l2, config.agent.memory.l3, config.agent.memory.l4):
        layer.vectors_enabled = False
    provider = LLMProviderSettings(provider_type="openai", display_name="Isolated", enabled=phase=="checkpoint")
    provider.api_key = provider.services.chat.api_key = "test-only"
    provider.base_url = provider.services.chat.base_url = "http://127.0.0.1:9/v1"
    selection = LLMSelectionSettings(provider_id="isolated", model="gpt-4o-mini")
    def save():
        assert save_config({
            "llm.providers": {"isolated": provider.model_dump(mode="json")},
            "llm.selections": {"core": selection.model_dump(mode="json")},
            "agent.memory": config.agent.memory.model_dump(mode="json"),
        })
        reload_config()
    save()
    await initialize_base_runtime()
    try:
        await initialize_agent_runtime()
        scheduler = get_container().runtime_bootstrap_context().scheduler.scheduler_service
        schedule_id = "memory-l3-summary:day"
        deadline = datetime.fromtimestamp(timestamp, timezone.utc)
        if phase == "checkpoint":
            assert await scheduler.get_schedule(schedule_id) is not None
            await asyncio.to_thread(scheduler._scheduler.modify_job, schedule_id, next_run_time=deadline)
        else:
            assert await scheduler.get_schedule(schedule_id) is None
            saved = await scheduler.repository.load_interval_deadlines()
            assert timestamp in saved.values()
            if phase == "resume":
                provider.enabled = True
                save()
                await initialize_agent_runtime()
                key = interval_cadence_hash(await scheduler.get_schedule(schedule_id))
                assert saved[key] == timestamp
                assert scheduler._scheduler.get_job(schedule_id).next_run_time == deadline
                assert key not in await scheduler.repository.load_interval_deadlines()
    finally:
        await shutdown_agent_runtime(strict=True)

asyncio.run(main())
'''


def _run_probe(tmp_path, script, *args):
    repo = Path(__file__).resolve().parents[3]
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(str(repo / path) for path in ("sdk/src", "chat-storage/src", "backend/src")),
    }
    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path / "service"), *args],
        env=env, cwd=repo, capture_output=True, text=True, timeout=90,
    )
    assert result.returncode == 0, result.stdout[-6000:] + result.stderr[-6000:]
    return result.stdout


def test_model_configuration_reuses_storage_and_resumes_capabilities(tmp_path):
    assert _run_probe(tmp_path, _RUNTIME_PROBE).count("ROUNDTRIP") == 3


def test_keyword_search_needs_neither_core_model_nor_l2(tmp_path):
    _run_probe(tmp_path, _RUNTIME_PROBE, "without-l2")


def test_deferred_boot_keeps_interval_until_contributor_resumes_after_restart(tmp_path):
    deadline = str(round(time.time() + 600, 6))
    for phase in ("checkpoint", "defer", "resume"):
        _run_probe(tmp_path, _DEADLINE_PROBE, phase, deadline)
