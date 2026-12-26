"""Batch outreach producer stays quiet mid-job and derives stable terminal intents."""
from magi.db.runner import run_upgrade_database

import pytest

from magi.agent.background import BackgroundTask, BackgroundTaskSpec
from magi.agent.batch.contracts import BatchJobStatus, BatchItemStatus, BatchRunIdentity, ItemOutcome
from magi.outreach.contracts import OutreachKind
from magi.outreach.lifecycle import OutreachModule
from magi_plugin_sdk.run_trigger import RunTrigger
from magi.agent.batch.store import BatchStore
from magi.outreach.producers import background_completion as bc


def _task(job):
    return BackgroundTask.new(BackgroundTaskSpec(
        user_id="alice", session_id="s1", origin_turn_id="u", title="Movies", goal="task",
        execution_preset="batch", allow_memory_lookup=False,
        trigger=RunTrigger(
            trigger_type="batch", source_channel="batch", requester="alice", priority="background",
            correlation=[job.job_id], payload={"lease_owner": "A"},
        ),
    ), task_id="A")


@pytest.fixture
def store(tmp_path, monkeypatch):
    db = tmp_path / "batch.db"
    run_upgrade_database("batch", db)
    s = BatchStore(db_path=str(db))
    monkeypatch.setattr(bc, "default_batch_store", lambda: s)
    return s


async def _job(store, n):
    job = await store.create_job(
        title="Movies", owner="alice", origin_session_id="s1", origin_turn_id="u",
        handler_config={"prompt": "p"}, seed_spec={}, max_attempts=1,
    )
    await store.add_items(job.job_id, [{"path": f"/{i}.mkv"} for i in range(n)])
    await store.set_job_status(job.job_id, BatchJobStatus.RUNNING)
    return await store.get_job(job.job_id)


@pytest.mark.asyncio
async def test_midbatch_stays_quiet(store):
    job = await _job(store, 5)
    await store.lease_next_batch(job.job_id, limit=2, lease_owner="A", now_ms=1)
    # 2 running, 3 pending → mid-job → no notification
    assert await bc.batch_job_intent(_task(job), BatchRunIdentity(job.job_id, "A")) is None


@pytest.mark.asyncio
async def test_terminal_job_produces_stable_report_intent_identity(store):
    job = await _job(store, 3)
    leased = await store.lease_next_batch(
        job.job_id, limit=3, lease_owner="A", now_ms=1
    )
    await store.update_items(
        job.job_id, [ItemOutcome(item_id=i.item_id, status=BatchItemStatus.DONE) for i in leased], lease_owner="A")
    assert await bc.batch_job_intent(_task(job), BatchRunIdentity(job.job_id, "A")) is None
    await store.settle_lease(job.job_id, "A")
    assert await bc.batch_job_intent(_task(job), BatchRunIdentity(job.job_id, "A")) is None
    assert await store.finish_if_drained(job.job_id)
    job = await store.get_job(job.job_id)
    intent = await bc.batch_job_intent(_task(job), BatchRunIdentity(job.job_id, "A"))
    repeated = await bc.batch_job_intent(_task(job), BatchRunIdentity(job.job_id, "A"))
    assert intent is not None
    assert repeated is not None
    assert intent.user_id == "alice"
    assert intent.title == "Movies"
    assert intent.kind is OutreachKind.TASK_COMPLETED and intent.payload["counts"] == {"done": 3}
    assert intent.payload["batch_job_id"] == job.job_id
    assert intent.correlation_id == repeated.correlation_id
    assert intent.correlation_id.startswith(f"{job.job_id}:terminal:")
    assert intent.completed_at_ms == job.updated_at_ms
    assert intent == repeated


@pytest.mark.asyncio
async def test_review_and_failures_are_explicitly_partial(store, monkeypatch):
    job = await _job(store, 4)
    leased = await store.lease_next_batch(job.job_id, limit=4, lease_owner="A", now_ms=1)
    await store.update_items(job.job_id, [
        ItemOutcome(item_id=leased[0].item_id, status=BatchItemStatus.DONE),
        ItemOutcome(item_id=leased[1].item_id, status=BatchItemStatus.DONE),
        ItemOutcome(item_id=leased[2].item_id, status=BatchItemStatus.NEEDS_REVIEW, review_reason="?"),
        ItemOutcome(item_id=leased[3].item_id, status=BatchItemStatus.FAILED, error="x"),
    ], lease_owner="A")
    await store.settle_lease(job.job_id, "A")
    assert await store.finish_if_drained(job.job_id)
    identity = BatchRunIdentity(job.job_id, "A")
    intent = await bc.batch_job_intent(_task(job), identity)
    assert intent is not None and intent.kind is OutreachKind.TASK_PARTIAL
    monkeypatch.setattr("magi.personality.communication.get_user_preference", lambda *_: "en")
    assert (await OutreachModule._compose(intent)) == "2 of 4 completed. Pending review 1, failed 1, skipped 0."
    monkeypatch.setattr("magi.personality.communication.get_user_preference", lambda *_: "zh")
    assert "待复核 1 项" in await OutreachModule._compose(intent)
    for field in ("session_id", "origin_turn_id", "user_id", "workspace_path"):
        changed = _task(job)
        setattr(changed.spec, field, "other")
        assert await bc.batch_job_intent(changed, identity) is None


@pytest.mark.asyncio
async def test_awaiting_review_alone_is_not_a_success_notice(store):
    job = await _job(store, 1)
    [item] = await store.lease_next_batch(job.job_id, limit=1, lease_owner="A")
    await store.settle_lease(job.job_id, "A", cancelled=True)
    assert await store.finish_if_drained(job.job_id)
    intent = await bc.batch_job_intent(_task(job), BatchRunIdentity(job.job_id, "A"))
    assert intent.kind is OutreachKind.TASK_PARTIAL
    assert intent.payload["counts"] == {"needs_review": 1}
    current = await store.get_item(job.job_id, item.item_id)
    assert await store.apply_review(job.job_id, item.item_id, "approve", review_version=current.updated_at_ms)
    assert await bc.batch_job_intent(_task(job), BatchRunIdentity(job.job_id, "A")) is None
