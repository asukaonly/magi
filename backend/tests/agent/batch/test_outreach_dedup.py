"""Batch outreach producer stays quiet mid-job and derives stable terminal intents."""
from magi.db.runner import run_upgrade_database

import pytest

from magi.agent.batch.contracts import BatchJobStatus, BatchItemStatus, ItemOutcome
from magi.agent.batch.store import BatchStore
from magi.outreach.producers import background_completion as bc


class _FakeTask:
    def __init__(self, goal, user_id="alice", session_id="s1"):
        self.spec = type("_S", (), {
            "goal": goal, "user_id": user_id, "session_id": session_id,
            "title": "Movies", "pending_message_id": None,
        })()


@pytest.fixture
def store(tmp_path, monkeypatch):
    db = tmp_path / "batch.db"
    run_upgrade_database("batch", db)
    s = BatchStore(db_path=str(db))
    monkeypatch.setattr(bc, "default_batch_store", lambda: s)
    return s


def _goal(job_id):
    return f"process items\nBATCH_JOB_ID: {job_id}\n[...]"


async def _job(store, n):
    job = await store.create_job(
        title="Movies", owner="alice", origin_session_id="s1", origin_turn_id="u",
        handler_config={"prompt": "p"}, seed_spec={},
    )
    await store.add_items(job.job_id, [{"path": f"/{i}.mkv"} for i in range(n)])
    await store.set_job_status(job.job_id, BatchJobStatus.RUNNING)
    return await store.get_job(job.job_id)


@pytest.mark.asyncio
async def test_midbatch_stays_quiet(store):
    job = await _job(store, 5)
    await store.lease_next_batch(job.job_id, limit=2, lease_owner="A", now_ms=1)
    # 2 running, 3 pending → mid-job → no notification
    assert await bc.batch_job_intent(_FakeTask(_goal(job.job_id)), job.job_id) is None


@pytest.mark.asyncio
async def test_terminal_job_produces_stable_report_intent_identity(store):
    job = await _job(store, 3)
    leased = await store.lease_next_batch(
        job.job_id, limit=3, lease_owner="A", now_ms=1
    )
    await store.update_items(
        job.job_id, [ItemOutcome(item_id=i.item_id, status=BatchItemStatus.DONE) for i in leased], lease_owner="A")
    intent = await bc.batch_job_intent(_FakeTask(_goal(job.job_id)), job.job_id)
    repeated = await bc.batch_job_intent(_FakeTask(_goal(job.job_id)), job.job_id)
    assert intent is not None
    assert repeated is not None
    assert intent.user_id == "alice"
    assert intent.title == "Movies"
    assert "3/3 done" in intent.facts
    assert intent.payload["batch_job_id"] == job.job_id
    assert intent.correlation_id == repeated.correlation_id
    assert intent.correlation_id.startswith(f"{job.job_id}:terminal:")
    assert intent.completed_at_ms == job.updated_at_ms
    assert intent == repeated


@pytest.mark.asyncio
async def test_job_done_with_review_and_failures(store):
    job = await _job(store, 4)
    leased = await store.lease_next_batch(job.job_id, limit=4, lease_owner="A", now_ms=1)
    await store.update_items(job.job_id, [
        ItemOutcome(item_id=leased[0].item_id, status=BatchItemStatus.DONE),
        ItemOutcome(item_id=leased[1].item_id, status=BatchItemStatus.DONE),
        ItemOutcome(item_id=leased[2].item_id, status=BatchItemStatus.NEEDS_REVIEW, review_reason="?"),
        ItemOutcome(item_id=leased[3].item_id, status=BatchItemStatus.FAILED, error="x"),
    ], lease_owner="A")
    intent = await bc.batch_job_intent(_FakeTask(_goal(job.job_id)), job.job_id)
    assert intent is not None
    assert "need review" in intent.facts and "failed" in intent.facts
