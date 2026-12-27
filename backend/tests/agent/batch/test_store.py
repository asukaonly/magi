import asyncio
import sqlite3

import pytest

from _shared.sqlite_privacy import assert_sqlite_fragment_absent
from magi.agent.batch.contracts import BatchItemStatus, BatchJobStatus, ItemOutcome
from magi.agent.batch.contracts import BatchRunIdentity
from magi.agent.budget_root import TaskBudgetRoot
from magi.agent.execution.task_budget import TaskBudgetExceeded, TaskExecutionBudget
from magi.agent.batch.store import BatchStore
from magi.db.runner import get_migration_target, run_upgrade_head
from magi.utils.runtime import RuntimePaths

@pytest.fixture
def store(tmp_path):
    runtime = RuntimePaths(tmp_path)
    target = get_migration_target("batch")
    run_upgrade_head(runtime, targets=(target,))
    assert target.db_path(runtime) == runtime.batch_db_path
    return BatchStore(db_path=str(runtime.batch_db_path))


async def _make_job(store, *, running=True, **over):
    kwargs = dict(
        title="t", owner="local_user", origin_session_id="s1",
        origin_turn_id="u1",
        handler_config={"prompt": "Suggest names"}, seed_spec={"source": "fs"},
    )
    kwargs.update(over)
    kwargs.setdefault("concurrency", 5)
    job = await store.create_job(**kwargs)
    if running:
        await store.set_job_status(job.job_id, BatchJobStatus.RUNNING)
    return await store.get_job(job.job_id)


# === jobs / items =========================================================

@pytest.mark.asyncio
async def test_create_job_then_get_round_trip(store):
    assert await store.get_job("missing") is None
    job = await _make_job(store, running=False)
    assert job.job_id
    assert job.status == BatchJobStatus.PLANNING
    assert job.handler_config == {"prompt": "Suggest names"}
    assert job.batch_size == 15

    fetched = await store.get_job(job.job_id)
    assert fetched == job

    async with store._connect() as db:
        assert (await (await db.execute("PRAGMA journal_mode")).fetchone())[0].lower() == "wal"
        assert (await (await db.execute("PRAGMA busy_timeout")).fetchone())[0] == 5000
    reopened = BatchStore(db_path=store._db_path)
    assert await reopened.get_job(job.job_id) == job


@pytest.mark.asyncio
async def test_add_items_seeds_pending(store):
    job = await _make_job(store)
    n = await store.add_items(job.job_id, [{"path": "/a.mkv"}, {"path": "/b.mp4"}])
    assert n == 2

    items = await store.list_by_status(job.job_id, BatchItemStatus.PENDING)
    assert len(items) == 2
    assert {i.input["path"] for i in items} == {"/a.mkv", "/b.mp4"}
    assert all(i.status == BatchItemStatus.PENDING for i in items)
    assert all(i.attempts == 0 for i in items)


@pytest.mark.asyncio
async def test_clear_all_removes_jobs_and_content_payloads(store):
    private_marker = "magi-batch-private-marker-that-must-not-survive"
    first = await _make_job(store)
    second = await _make_job(store, origin_session_id="s2", origin_turn_id="u2")
    await store.add_items(
        first.job_id,
        [{"secret": private_marker}, {"secret": "second"}],
    )
    await store.add_items(second.job_id, [{"secret": "third"}])

    counts = await store.clear_all()

    assert counts == {"batch_items": 3, "batch_jobs": 2}
    assert await store.get_job(first.job_id) is None
    assert await store.get_job(second.job_id) is None
    assert await store.list_jobs_by_status(BatchJobStatus.PLANNING) == []
    assert_sqlite_fragment_absent(store._db_path, private_marker)


# === lease ================================================================

@pytest.mark.asyncio
async def test_lease_marks_running_and_returns_items(store):
    job = await _make_job(store)
    await store.add_items(job.job_id, [{"path": f"/{i}.mkv"} for i in range(5)])

    leased = await store.lease_next_batch(
        job.job_id, limit=3, lease_owner="run-A", now_ms=1_000
    )
    assert len(leased) == 3
    assert all(i.status == BatchItemStatus.RUNNING for i in leased)
    assert all(i.lease_owner == "run-A" for i in leased)
    assert len(await store.list_by_status(job.job_id, BatchItemStatus.PENDING)) == 2


@pytest.mark.asyncio
async def test_lease_does_not_double_claim(store):
    job = await _make_job(store, batch_size=2)
    await store.add_items(job.job_id, [{"path": f"/{i}.mkv"} for i in range(3)])

    a = await store.lease_next_batch(job.job_id, limit=2, lease_owner="A", now_ms=1)
    b = await store.lease_next_batch(job.job_id, limit=2, lease_owner="B", now_ms=1)
    a_ids = {i.item_id for i in a}
    b_ids = {i.item_id for i in b}
    assert a_ids.isdisjoint(b_ids)
    assert len(a) == 2 and len(b) == 1

    assert (
        await store.lease_next_batch(job.job_id, limit=2, lease_owner="C", now_ms=1)
        == []
    )
    running = await store.list_by_status(job.job_id, BatchItemStatus.RUNNING)
    assert {item.item_id for item in running} == a_ids | b_ids
    assert {item.lease_owner for item in running} == {"A", "B"}


# === update_items =========================================================

@pytest.mark.asyncio
async def test_update_items_writes_outcomes(store):
    job = await _make_job(store)
    await store.add_items(job.job_id, [{"path": "/a.mkv"}, {"path": "/b.mkv"}])
    leased = await store.lease_next_batch(job.job_id, limit=2, lease_owner="A", now_ms=1)
    a, b = leased[0], leased[1]

    updated = await store.update_items(job.job_id, [
        ItemOutcome(item_id=a.item_id, status=BatchItemStatus.DONE, result={"new": "X (2020).mkv"}),
        ItemOutcome(item_id=b.item_id, status=BatchItemStatus.NEEDS_REVIEW, review_reason="ambiguous"),
    ], lease_owner="A")
    assert updated == 2

    ra = await store.get_item(job.job_id, a.item_id)
    rb = await store.get_item(job.job_id, b.item_id)
    assert ra.status == BatchItemStatus.DONE and ra.result == {"new": "X (2020).mkv"}
    assert ra.attempts == 1
    assert rb.status == BatchItemStatus.NEEDS_REVIEW and rb.review_reason == "ambiguous"


@pytest.mark.asyncio
async def test_update_items_only_touches_running(store):
    job = await _make_job(store)
    await store.add_items(job.job_id, [{"path": "/a.mkv"}])
    leased = await store.lease_next_batch(job.job_id, limit=1, lease_owner="A", now_ms=1)
    iid = leased[0].item_id

    await store.update_items(job.job_id, [ItemOutcome(item_id=iid, status=BatchItemStatus.DONE)], lease_owner="A")
    with pytest.raises(ValueError):
        ItemOutcome(item_id=iid, status=BatchItemStatus.PENDING)
    n = await store.update_items(job.job_id, [ItemOutcome(item_id=iid, status=BatchItemStatus.FAILED)], lease_owner="A")
    assert n == 0
    assert (await store.get_item(job.job_id, iid)).status == BatchItemStatus.DONE


# === counts / reclaim / reconcile =========================================


@pytest.mark.asyncio
async def test_elapsed_time_cannot_steal_a_live_lease(store):
    job = await _make_job(store)
    await store.add_items(job.job_id, [{"path": "one"}])
    first, = await store.lease_next_batch(
        job.job_id, limit=1, lease_owner="expired", now_ms=1,
    )
    await store.reconcile_scan(job.job_id)
    assert await store.get_item(job.job_id, first.item_id) == first
    assert await store.settle_lease(job.job_id, "expired", orphaned=True)
    second, = await store.lease_next_batch(
        job.job_id, limit=1, lease_owner="new", now_ms=1000,
    )
    update = ItemOutcome(item_id=first.item_id, status=BatchItemStatus.DONE)
    assert await store.update_items(job.job_id, [update], lease_owner="expired") == 0
    assert await store.get_item(job.job_id, first.item_id) == second
    invalid = ItemOutcome(item_id="other", status=BatchItemStatus.FAILED)
    assert await store.update_items(job.job_id, [update, invalid], lease_owner="new") == 0
    assert await store.update_items(job.job_id, [update], lease_owner="new") == 1
    assert await store.update_items(job.job_id, [update], lease_owner="new") == 0


@pytest.mark.asyncio
async def test_reclaim_owner_running_requeues_unreported(store):
    # A run leased 2 items but only reported one; the other is an orphan stuck
    # 'running' under the run's lease_owner with a still-valid lease.
    job = await _make_job(store)
    await store.add_items(job.job_id, [{"path": "/a"}, {"path": "/b"}])
    leased = await store.lease_next_batch(
        job.job_id, limit=2, lease_owner="A", now_ms=1
    )
    await store.update_items(
        job.job_id, [ItemOutcome(item_id=leased[0].item_id, status=BatchItemStatus.DONE)], lease_owner="A")

    assert await store.settle_lease(job.job_id, "A", now_ms=2)
    assert not await store.settle_lease(job.job_id, "A", now_ms=3)
    pend = await store.list_by_status(job.job_id, BatchItemStatus.PENDING)
    assert [i.item_id for i in pend] == [leased[1].item_id]
    assert pend[0].attempts == 1  # the dead run counts as a consumed attempt
    assert pend[0].lease_owner is None


@pytest.mark.asyncio
async def test_reclaim_owner_running_scoped_to_owner(store):
    # Two concurrent runs each hold one in-flight item. Reclaiming run A must
    # NOT touch run B's still-live item.
    job = await _make_job(store, batch_size=1)
    await store.add_items(job.job_id, [{"path": "/a"}, {"path": "/b"}])
    await store.lease_next_batch(job.job_id, limit=1, lease_owner="A", now_ms=1)
    b = await store.lease_next_batch(job.job_id, limit=1, lease_owner="B", now_ms=1)

    assert await store.settle_lease(job.job_id, "A", now_ms=2)
    assert not await store.settle_lease(job.job_id, "A", now_ms=3)
    still_running = await store.list_by_status(job.job_id, BatchItemStatus.RUNNING)
    assert [i.item_id for i in still_running] == [b[0].item_id]
    assert still_running[0].lease_owner == "B"


@pytest.mark.asyncio
async def test_reclaim_owner_running_dead_letters_when_exhausted(store):
    # With the dead run as the final allowed attempt, the orphan dead-letters to
    # 'failed' instead of looping pending -> running -> cap forever.
    job = await _make_job(store, max_attempts=1)
    await store.add_items(job.job_id, [{"path": "/a"}])
    await store.lease_next_batch(job.job_id, limit=1, lease_owner="A", now_ms=1)

    assert await store.settle_lease(job.job_id, "A", now_ms=2)
    assert not await store.settle_lease(job.job_id, "A", now_ms=3)
    failed = await store.list_by_status(job.job_id, BatchItemStatus.FAILED)
    assert len(failed) == 1
    assert failed[0].attempts == 1
    assert "orphaned" in (failed[0].error or "")


@pytest.mark.asyncio
async def test_reconcile_scan_complete_and_conflicts(store):
    job = await _make_job(store)
    await store.add_items(job.job_id, [{"path": "/a.mkv"}, {"path": "/b.mkv"}])
    initial = await store.reconcile_scan(job.job_id)
    assert initial.counts == {"pending": 2} and initial.complete is False
    leased = await store.lease_next_batch(
        job.job_id, limit=2, lease_owner="A", now_ms=1
    )
    await store.update_items(
        job.job_id,
        [
            ItemOutcome(
                item_id=leased[0].item_id,
                status=BatchItemStatus.DONE,
                result={"dedup_key": "Dune (2021).mkv"},
            ),
            ItemOutcome(
                item_id=leased[1].item_id,
                status=BatchItemStatus.DONE,
                result={"dedup_key": "Dune (2021).mkv"},
            ),
        ], lease_owner="A")
    rep = await store.reconcile_scan(job.job_id)
    assert rep.total == 2
    assert rep.counts.get("done") == 2
    assert rep.complete is True
    assert {frozenset(pair) for pair in rep.conflicts} == {
        frozenset(item.item_id for item in leased)
    }


@pytest.mark.parametrize("result", ['{"new_name": "X.mkv"}', "cannot identify", [], 42])
def test_report_requires_a_native_result_object(result):
    with pytest.raises(ValueError):
        ItemOutcome(item_id="item", status=BatchItemStatus.DONE, result=result)


@pytest.mark.asyncio
async def test_add_items_commits_each_chunk_before_consuming_more_input(store):
    job = await _make_job(store)
    observed = []
    with sqlite3.connect(store._db_path) as reader:

        def inputs():
            for index in range(5):
                count = reader.execute(
                    "SELECT COUNT(*) FROM batch_item WHERE job_id=?", (job.job_id,)
                ).fetchone()[0]
                observed.append(count)
                yield {"path": f"/{index}.mkv"}

        assert await store.add_items(job.job_id, inputs(), chunk_size=2) == 5
    assert observed == [0, 0, 2, 2, 4]
    items = await store.list_by_status(job.job_id, BatchItemStatus.PENDING)
    assert {item.input["path"] for item in items} == {f"/{i}.mkv" for i in range(5)}
    assert await store.add_items(job.job_id, iter([]), chunk_size=2) == 0
    assert await store.list_by_status(job.job_id, BatchItemStatus.PENDING) == items


@pytest.mark.asyncio
async def test_list_jobs_by_status(store):
    j1 = await _make_job(store)
    j2 = await _make_job(store, running=False)
    await store.set_job_status(j1.job_id, BatchJobStatus.RUNNING)
    running = await store.list_jobs_by_status(BatchJobStatus.RUNNING)
    assert [j.job_id for j in running] == [j1.job_id]
    planning = await store.list_jobs_by_status(BatchJobStatus.PLANNING)
    assert {j.job_id for j in planning} == {j2.job_id}


@pytest.mark.asyncio
async def test_reclaim_missing_owner_without_charging_attempt(store):
    job = await _make_job(store)
    await store.add_items(job.job_id, [{"path": "/a.mkv"}, {"path": "/b.mkv"}])
    # lease with a FAR-FUTURE expiry (NOT expired) — simulates a fresh lease at crash time
    await store.lease_next_batch(job.job_id, limit=2, lease_owner="dead", now_ms=10**12)
    assert len(await store.list_by_status(job.job_id, BatchItemStatus.RUNNING)) == 2
    assert await store.settle_lease(job.job_id, "dead", orphaned=True)
    assert all(i.attempts == 0 for i in await store.list_by_status(job.job_id, BatchItemStatus.PENDING))
    assert len(await store.list_by_status(job.job_id, BatchItemStatus.RUNNING)) == 0
    assert len(await store.list_by_status(job.job_id, BatchItemStatus.PENDING)) == 2

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,complete",
    [
        (BatchItemStatus.PENDING, False),
        (BatchItemStatus.RUNNING, False),
        (BatchItemStatus.NEEDS_REVIEW, False),
        (BatchItemStatus.DONE, True),
        (BatchItemStatus.FAILED, True),
        (BatchItemStatus.SKIPPED, True),
    ],
)
async def test_reconcile_mixed_done_and_each_state(store, status, complete):
    job = await _make_job(store, batch_size=1)
    await store.add_items(job.job_id, [{"index": i} for i in range(2)])
    done = (
        await store.lease_next_batch(
            job.job_id, limit=1, lease_owner="done", now_ms=0
        )
    )[0]
    await store.update_items(
        job.job_id, [ItemOutcome(item_id=done.item_id, status=BatchItemStatus.DONE)], lease_owner="done")
    if status != BatchItemStatus.PENDING:
        second = (
            await store.lease_next_batch(
                job.job_id, limit=1, lease_owner="second", now_ms=0
            )
        )[0]
        if status != BatchItemStatus.RUNNING:
            await store.update_items(
                job.job_id, [ItemOutcome(item_id=second.item_id, status=status)], lease_owner="second")
    expected = {"done": 2} if status == BatchItemStatus.DONE else {"done": 1, status.value: 1}
    assert await store.status_counts(job.job_id) == expected
    report = await store.reconcile_scan(job.job_id)
    assert report.counts == expected
    assert report.complete is complete
    assert report.total == 2
    assert report.conflicts == []

def _lease_budget(store, job, task_id):
    return TaskExecutionBudget(
        root=TaskBudgetRoot("background", task_id),
        store=store.lease_budget(BatchRunIdentity(job.job_id, task_id)),
    )


@pytest.mark.asyncio
async def test_lease_retries_and_database_reopens_preserve_job_usage(store):
    job = await _make_job(store, batch_size=2)
    await store.add_items(job.job_id, [{"n": 1}, {"n": 2}])
    first, second = await store.lease_next_batch(job.job_id, limit=2, lease_owner="original")
    original = _lease_budget(store, job, "original")
    await original.initialize()
    assert (original.max_llm_calls, original.max_worker_launches) == (30, 0)
    await original.reserve_llm_calls(28)
    await original.release_llm_calls()
    with pytest.raises(TaskBudgetExceeded):
        await original.reserve_worker_launches()
    await store.update_items(
        job.job_id, [ItemOutcome(item_id=first.item_id, status=BatchItemStatus.DONE)], lease_owner="original",
    )
    assert await store.settle_lease(job.job_id, "original")
    assert not await store.settle_lease(job.job_id, "original")
    with pytest.raises(PermissionError):
        await original.release_llm_calls()

    restarted = BatchStore(db_path=store._db_path)
    retry, = await restarted.lease_next_batch(job.job_id, limit=2, lease_owner="retry")
    assert retry.item_id == second.item_id
    current = _lease_budget(restarted, job, "retry")
    await current.initialize()
    assert (current.max_llm_calls, current.llm_calls) == (3, 0)
    await current.reserve_llm_calls(3)
    with pytest.raises(TaskBudgetExceeded):
        await current.reserve_llm_calls()
    assert await restarted.settle_lease(job.job_id, "retry")
    assert not await restarted.lease_next_batch(job.job_id, limit=2, lease_owner="extra")
    current_job = await store.get_job(job.job_id)
    assert current_job.max_llm_calls == current_job.llm_calls == 30
    assert await store.status_counts(job.job_id) == {"done": 1, "needs_review": 1}
    assert (await store.get_item(job.job_id, second.item_id)).review_reason == "job_budget_exhausted"
    await restarted.finish_if_drained(job.job_id)
    assert (await restarted.get_job(job.job_id)).status is BatchJobStatus.RECONCILING


@pytest.mark.asyncio
async def test_competing_leases_cannot_multiply_or_refund_each_others_share(store):
    job = await _make_job(store, batch_size=2)
    await store.add_items(job.job_id, [{"n": 1}, {"n": 2}, {"n": 3}])
    async def claim(owner):
        return await store.lease_next_batch(job.job_id, limit=1, lease_owner=owner)
    claims = await asyncio.gather(*(claim(f"owner-{i}") for i in range(4)))
    owners = [rows[0].lease_owner for rows in claims if rows]
    assert len(owners) == 2
    a, b = (_lease_budget(store, job, owner) for owner in owners)
    await asyncio.gather(a.reserve_llm_calls(29), b.reserve_llm_calls(30))
    rivals = [_lease_budget(store, job, owners[0]) for _ in range(4)]
    outcomes = await asyncio.gather(*(c.reserve_llm_calls() for c in rivals), return_exceptions=True)
    assert outcomes.count(None) == 1
    assert sum(isinstance(exc, TaskBudgetExceeded) for exc in outcomes) == 3
    assert not await claim("while_active")
    assert await store.status_counts(job.job_id) == {"running": 2, "pending": 1}
    await a.release_llm_calls()
    assert await store.settle_lease(job.job_id, owners[0])
    assert await claim("only_one_left")
    final = _lease_budget(store, job, "only_one_left")
    await final.initialize()
    assert final.max_llm_calls == 1
    assert (await store.get_job(job.job_id)).llm_calls == 59
    await final.reserve_llm_calls()
    assert (await store.get_job(job.job_id)).llm_calls == 60
    with pytest.raises(ValueError):
        await final.release_llm_calls(2)
    await store.clear_all()
    with pytest.raises(PermissionError):
        await final.release_llm_calls()


@pytest.mark.asyncio
async def test_batch_capacity_respects_pause_and_orphan_recovery(store):
    job = await _make_job(store)
    await store.add_items(job.job_id, [{"n": 1}])
    assert await store.lease_next_batch(job.job_id, limit=15, lease_owner="missing")
    assert await store.settle_lease(job.job_id, "missing", orphaned=True)
    assert await store.lease_next_batch(job.job_id, limit=15, lease_owner="new")
    budget = _lease_budget(store, job, "new")
    await budget.initialize()
    assert budget.max_llm_calls == 30 and budget.llm_calls == 0
    await budget.reserve_llm_calls(2)
    await store.set_paused(job.job_id, paused=True)
    with pytest.raises(PermissionError):
        await budget.reserve_llm_calls()
    await budget.release_llm_calls()
    assert (await store.get_job(job.job_id)).llm_calls == 1
    assert await store.settle_lease(job.job_id, "new")
    assert await store.status_counts(job.job_id) == {"needs_review": 1}

@pytest.mark.asyncio
async def test_migration_never_replays_an_unmetered_lease(tmp_path):
    from magi.db.runner import run_upgrade_database

    path = tmp_path / "batch.db"
    run_upgrade_database("batch", path, revision="v3")
    with sqlite3.connect(path) as db:
        db.execute("""
            INSERT INTO batch_job(job_id, title, owner, status, created_at_ms, updated_at_ms)
            VALUES ('job', 'test', 'user', 'running', 1, 1)
        """)
        db.execute("""
            INSERT INTO batch_item(job_id, item_id, input, status, lease_owner, updated_at_ms)
            VALUES ('job', 'a', '{}', 'running', 'old', 1), ('job', 'b', '{}', 'done', 'old', 1),
                   ('job', 'c', '{}', 'pending', NULL, 1)
        """)
    run_upgrade_database("batch", path)
    migrated = BatchStore(db_path=str(path))
    assert (await migrated.get_job("job")).status is BatchJobStatus.PAUSED
    assert (await migrated.get_item("job", "a")).review_reason == "unmetered_attempt"
    assert await migrated.status_counts("job") == {"done": 1, "needs_review": 1, "pending": 1}
    assert not await migrated.lease_owners("job")
    assert not await migrated.lease_next_batch("job", limit=15, lease_owner="new")
    await migrated.set_paused("job", paused=False)
    item, = await migrated.lease_next_batch("job", limit=15, lease_owner="new")
    assert item.item_id == "c"
