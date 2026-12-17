"""Exercise durable chat scheduling without sleeping or forcing background flushes."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiosqlite
import pytest

from magi.events.events import EventTypes
from magi.memory.l2.batch_models import L2BatchJob
from magi.memory.l2.pipeline.buffers import ExtractionQueue
from magi.memory.l2.projection.chat_schedule import chat_owner
from magi.memory.l2.projection.queue import ProjectionJobQueue
from magi.memory.l2.store import L2CognitionStore
from magi.memory.store_ingestion import MemoryIngestionMixin

OWNER = chat_owner("user", "session")


@pytest.fixture
async def queue(tmp_path):
    path = str(tmp_path / "memory.db")
    await L2CognitionStore(db_path=path).initialize()
    return ProjectionJobQueue(db_path=path)


async def add(queue, key, *, age=0, owner=OWNER, status="pending", direct=False):
    await queue.enqueue(
        event_id=key, source="chat", event_type=EventTypes.USER_MESSAGE,
        batch_owner=owner, max_events=1 if direct else 12, max_wait_seconds=1 if direct else 30,
    )
    async with aiosqlite.connect(queue.db_path) as db:
        await db.execute(
            "UPDATE l2_projection_jobs SET created_at=?, status=? WHERE event_id=?",
            (time.time() - age, status, key),
        )
        await db.commit()


async def take(queue, **kwargs):
    return [row["event_id"] for row in await queue.claim_ready(consumer_name="worker", limit=60, **kwargs)]


@pytest.mark.asyncio
@pytest.mark.parametrize("previous_age,wait", [(None, 1.5), (50, 1.5), (12, 7)])
async def test_first_and_resume_are_measured_from_last_arrival_even_after_restart(queue, previous_age, wait):
    if previous_age:
        await add(queue, "old", status="completed", age=previous_age)
    await add(queue, "other", status="completed", age=2, owner=chat_owner("someone", "session"))
    start = time.time()
    await add(queue, "new")
    deadlines = []
    assert await take(ProjectionJobQueue(db_path=queue.db_path), on_deferred_until=deadlines.append) == []
    [due] = deadlines
    assert start + wait <= due <= time.time() + wait


@pytest.mark.asyncio
@pytest.mark.parametrize("ages", [(15, 13), (31, 1)])
async def test_continuing_chat_batches_until_idle_or_oldest_deadline(queue, ages):
    await add(queue, "first", status="completed", age=35)
    for i, age in enumerate(ages):
        await add(queue, str(i), age=age)
    assert await take(queue) == ["0", "1"]


@pytest.mark.asyncio
async def test_new_message_moves_idle_deadline_but_never_moves_oldest_deadline(queue):
    await add(queue, "first", status="completed", age=32)
    await add(queue, "a", age=28)
    await add(queue, "b")
    deadlines = []
    assert await take(queue, on_deferred_until=deadlines.append) == []
    assert 1 < deadlines[0] - time.time() <= 2


@pytest.mark.asyncio
async def test_pending_predecessor_cannot_be_overtaken_by_hint_or_manual_flush(queue):
    await add(queue, "first", age=3)
    await add(queue, "answer")
    assert await queue.expedite_chat(event_id="answer", owner=OWNER)
    assert not await queue.expedite_chat(event_id="answer", owner=OWNER)
    assert await take(queue) == ["first"]
    assert not await queue.expedite_chat(event_id="first", owner=OWNER)
    assert await take(queue) == []
    assert await queue.claim(consumer_name="manual", limit=60) == []
    await add(queue, "separate", direct=True, owner=chat_owner("user", "separate"))
    assert await take(queue) == ["separate"]


@pytest.mark.asyncio
async def test_post_commit_suggestion_advances_only_next_reply_even_in_catch_up(queue, monkeypatch):
    monkeypatch.setattr("magi.memory.l2.projection.queue.DEFAULT_L2_CATCH_UP_PENDING_THRESHOLD", 1)
    await add(queue, "proposal", status="completed", age=4)
    await add(queue, "reply", age=1)
    await add(queue, "ordinary")
    assert await take(queue) == []
    async with aiosqlite.connect(queue.db_path) as db:
        await db.execute(
            """INSERT INTO l2_chat_changes(event_id,change_id,action,created_at)
               VALUES ('proposal','change','suggest',?)""", (time.time(),),
        )
        await db.commit()
    assert await take(queue) == ["reply"]
    assert await take(queue) == []


@pytest.mark.asyncio
async def test_hint_cannot_revive_terminal_or_backoff_jobs_or_reach_other_scopes(queue):
    await add(queue, "done", status="completed", age=8)
    await add(queue, "retry", age=6)
    await add(queue, "later", direct=True)
    async with aiosqlite.connect(queue.db_path) as db:
        await db.execute(
            "UPDATE l2_projection_jobs SET next_retry_at=?, attempt_count=1 WHERE event_id='retry'",
            (time.time() + 60,),
        )
        await db.commit()
    assert await take(queue) == []
    assert not await queue.expedite_chat(event_id="retry", owner=OWNER)
    assert not await queue.expedite_chat(event_id="done", owner=OWNER)
    await add(queue, "wrong", owner=chat_owner("user", "wrong"))
    assert not await queue.expedite_chat(event_id="wrong", owner=OWNER)


@pytest.mark.asyncio
async def test_hint_requires_one_live_origin_and_wakes_only_after_durable_change(queue):
    await add(queue, "id", age=2)
    event = SimpleNamespace(
        user_id="user", session_id="session", source="chat", event_type=EventTypes.USER_MESSAGE,
        turn_id="turn", idempotency_key="msg", metadata_json=None,
        session_seq=3, content="Same request", event_id="id",
    )
    memory = MemoryIngestionMixin()
    memory.l1 = AsyncMock()
    memory.l1.list_active_event_ids_by_chat_sources.return_value = ["id"]
    memory.l1.get_active_memory_events.return_value = {"id": event}
    memory.l2 = SimpleNamespace(projection_jobs=queue)
    calls = []
    memory.l2_pipeline = SimpleNamespace(notify_projection_work=lambda: calls.append("woken"))
    exp = memory.expedite_chat_projection
    assert not await exp(user_id="user", session_id="unrelated", turn_id="turn")
    assert not await exp(user_id="user", session_id="session", turn_id="other")
    memory.l1.query_session_event_window.return_value = [
        dict(event_type=EventTypes.USER_MESSAGE, event_id="prior", content=event.content)
    ]
    assert not await exp(user_id="user", session_id="session", turn_id="turn")
    memory.l1.query_session_event_window.return_value = []
    assert await exp(user_id="user", session_id="session", turn_id="turn")
    assert not await exp(user_id="user", session_id="session", turn_id="turn")
    assert calls == ["woken"]
    assert await take(queue) == ["id"]


@pytest.mark.asyncio
async def test_live_priority_is_bounded_and_shutdown_drains_accepted_jobs():
    q = ExtractionQueue(maxsize=3)
    def job(key, live):
        return L2BatchJob(key, key, [{"event_id": key}], "ready", 1, interactive=live)
    await q.put(job("bulk", False))
    await q.put(job("first", True))
    await q.put(job("second", True))
    assert (await q.get()).job_id == "first"
    await q.put(job("third", True))
    assert (await q.get()).job_id == "second"
    await q.put(None)
    assert (await q.get()).job_id == "bulk"
    assert (await q.get()).job_id == "third"
    assert await q.get() is None


@pytest.mark.asyncio
async def test_hint_advances_existing_prefix_and_leaves_followup_pending(queue):
    await add(queue, "old", status="completed", age=12)
    await add(queue, "normal", age=4)
    await add(queue, "request", age=2)
    await add(queue, "later")
    assert await take(queue) == []
    assert await queue.expedite_chat(event_id="request", owner=OWNER)
    assert await take(queue) == ["normal", "request"]
    assert await take(queue) == []
