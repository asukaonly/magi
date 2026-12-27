"""Watch progress through real, provider-owned event and task stores."""

from contextlib import asynccontextmanager
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from _shared.memory_stores import build_l1_store
from magi.memory.event_contracts import IngestTarget, MemoryDomain, MemoryEvent, RetentionClass, TomDepth
from magi.memory.reflection_evidence import ReflectionEvidenceReader
from magi.personal_tasks.service import PersonalTaskService
from magi.personal_tasks.store import PersonalTaskStore
from magi.personal_tasks.watch_models import WatchFields, WatchMutation
from magi.personal_tasks.watch_service import AttentionWatchService

USER = "local_user"
START = 1_780_000_000.0


def event(name: str, captured: float, **options) -> MemoryEvent:
    row = MemoryEvent(
        event_id=name, correlation_id=name, timestamp=captured - 1000, created_at=captured,
        event_type="USER_MESSAGE", source="notes", source_item_id=name, user_id=USER,
        memory_domain=MemoryDomain.USER_AUTHORED, ingest_target=IngestTarget.L1_ONLY,
        cognition_eligible=True, tom_depth=TomDepth.NONE, retention_class=RetentionClass.COMPRESSIBLE,
        session_id=None, turn_id=None, task_id=None, content="A saved record about the release " + name,
        author_type="user", content_type="text", importance_score=0.5, level=1,
    )
    return replace(row, **options)


@asynccontextmanager
async def guard():
    yield


@pytest.fixture
async def timeline(tmp_path, personal_service, monkeypatch, ensure_db_schema):
    clock = SimpleNamespace(now=START)
    clock.time = lambda: clock.now
    for module in ("watch_service", "watch_store"):
        monkeypatch.setattr(f"magi.personal_tasks.{module}.time", clock)
    path = tmp_path / "memory.db"
    ensure_db_schema("memory_shared", path)
    l1 = build_l1_store(db_path=str(tmp_path / "events.db"))
    await l1.initialize()
    memory = SimpleNamespace(l1=l1, memory_db_path=str(path), memory_operation_guard=guard,
                             memory_operation_epoch=lambda: 1)
    await l1.store(event("existing", START - 2))
    await l1.store(event("foreign", START - 1, user_id="someone", source="private"))
    prompts = []

    async def generate(prompt, review, dispatch):
        await dispatch()
        assert not review
        prompts.append([row["event_id"] for row in json.loads(prompt)["evidence"]])
        return '{"matched":false}'

    def open_service():
        service = PersonalTaskService(PersonalTaskStore(personal_service.store.db_path))
        return AttentionWatchService(service, ReflectionEvidenceReader(memory), generate)

    service = open_service()
    try:
        result = await service.mutate(USER, WatchMutation(
            request_id="start", action="create", fields=WatchFields(
                title="Release", condition="When the launch date is confirmed", sources=["notes"],
                expires_at=START + 3 * 86400,
            ),
        ))
        yield SimpleNamespace(clock=clock, service=service, memory=memory, add=l1.store,
                              prompts=prompts, identity=result.watch.id, restart=open_service)
    finally:
        await l1.shutdown()


async def test_late_delivery_uses_durable_ingestion_position_and_original_scope(timeline):
    h = timeline
    assert (await h.service.page(USER)).sources == ["notes"]
    await h.add(event("z", START + 300))
    h.clock.now += 3600
    await h.service.tick(USER)
    assert h.prompts == [["z"]]
    await h.add(event("late", START + 2))
    await h.add(event("a", START + 300))
    await h.add(event("old", START - 1))
    await h.add(event("group", START + 4, metadata_json={"visibility_scope": "group"}))
    await h.add(event("assistant", START + 5, author_type="assistant"))
    await h.add(event("redact", START + 6, metadata_json={"exclude_from_llm": True}))
    await h.add(event("other", START + 7, user_id="other"))
    resumed = h.restart()
    h.clock.now += 3600
    await resumed.tick(USER)
    h.clock.now += 3600
    await resumed.tick(USER)
    assert h.prompts == [["z"], ["late", "a"]]


async def test_pause_and_resume_reopen_only_for_newly_authorized_events(timeline):
    h = timeline
    h.clock.now += 30
    for command, version in (("pause", 1), ("resume", 2)):
        await h.service.mutate(USER, WatchMutation(
            request_id=command, action=command, watch_id=h.identity, expected_version=version,
        ))
        if command == "pause":
            h.clock.now += 20
            await h.add(event("during", h.clock.now))
            await h.add(event("future-clock", h.clock.now + 120))
            await h.service.tick(USER)
            h.clock.now += 20
    await h.add(event("late-paused", h.clock.now - 1))
    await h.add(event("after", h.clock.now + 1))
    h.clock.now += 3600
    await h.service.tick(USER)
    assert h.prompts == [["after"]]


async def test_failed_and_deferred_attempts_do_not_consume_backlog_or_claim_coverage(timeline):
    h = timeline
    for i in range(26):
        await h.add(event(f"e{i:02d}", START + 20))
    h.clock.now += 3600

    async def failed(*_args):
        raise TimeoutError("test")

    h.service.generate = failed
    await h.service.tick(USER)
    first = await h.service.get(USER, h.identity)
    assert first.check_status == "failed" and first.last_checked_at is None
    restart = h.restart()
    await restart.tick(USER)
    assert not h.prompts
    h.clock.now += 3600
    await restart.tick(USER)
    assert h.prompts == [[f"e{i:02d}" for i in range(24)]]
    partial = await restart.get(USER, h.identity)
    assert partial.has_backlog and partial.last_checked_at == h.clock.now
    h.clock.now += 3600
    await restart.tick(USER)
    deferred = await restart.get(USER, h.identity)
    assert deferred.check_status == "deferred" and deferred.has_backlog
    assert deferred.last_checked_at == partial.last_checked_at
    assert len(h.prompts) == 1
    h.clock.now += 23 * 3600
    await restart.tick(USER)
    assert h.prompts[1:] == [["e24", "e25"]]
    assert not (await restart.get(USER, h.identity)).has_backlog


async def test_filtered_rows_cannot_starve_eligible_evidence(timeline):
    h = timeline
    for i in range(26):
        await h.add(event(f"n{i}", START + 1, cognition_eligible=False))
    await h.add(event("allowed", START + 2))
    h.clock.now += 3600
    await h.service.tick(USER)
    assert h.prompts == [["allowed"]]
