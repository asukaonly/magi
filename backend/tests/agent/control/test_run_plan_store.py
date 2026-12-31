from __future__ import annotations

import sqlite3

import pytest

from magi.agent.execution.action_binding import ActionReceipt
from magi.agent.execution.evidence import ToolExecutionEvidence
from magi.agent.execution.plan_evidence import PlanEvidence
from magi.control.run_plan import RunPlanError, RunPlanVersionConflict, TodoStatus
from magi.control.session_store import ControlSessionStore
from _shared.db_schema import apply_chain_schema


@pytest.mark.asyncio
async def test_run_plan_mutations_are_versioned_and_runtime_assigns_ids() -> None:
    store = ControlSessionStore()
    await store.initialize()

    created = await store.mutate_run_plan(
        "session-1",
        run_id="run-1",
        plan_id=None,
        expected_version=0,
        required=True,
        item_mutations=[{"content": "Inspect the failure", "proof": "tool", "target": "verify", "status": "in_progress"}],
    )

    assert created.version == 1
    assert created.required is True
    assert created.items[0].id
    assert created.items[0].status is TodoStatus.IN_PROGRESS

    with pytest.raises(RunPlanVersionConflict, match="stale plan version"):
        await store.mutate_run_plan(
            "session-1",
            run_id="run-1",
            plan_id=created.plan_id,
            expected_version=0,
            item_mutations=[],
        )

    updated = await store.mutate_run_plan(
        "session-1",
        run_id="run-1",
        plan_id=created.plan_id,
        expected_version=1,
        bind_target=PlanEvidence.for_dispatch([
            ToolExecutionEvidence("verify", True, "read_only", "read_only", evidence_id="evidence-1"),
        ], "").bind_target,
        item_mutations=[
            {
                "id": created.items[0].id,
                "status": "completed",
                "evidence_refs": ["evidence-1"],
            }
        ],
    )

    assert updated.version == 2
    assert updated.status.value == "completed"
    assert updated.items[0].evidence_refs == ("evidence-1",)


@pytest.mark.asyncio
async def test_run_plan_rejects_invalid_terminal_state() -> None:
    store = ControlSessionStore()
    await store.initialize()

    with pytest.raises(RunPlanError, match="evidence_ref"):
        await store.mutate_run_plan(
            "session-1",
            run_id="run-1",
            plan_id=None,
            expected_version=0,
            required=True,
            item_mutations=[{"content": "Claim success", "proof": "task", "status": "completed"}],
        )

    with pytest.raises(RunPlanError, match="only one todo"):
        await store.mutate_run_plan(
            "session-1",
            run_id="run-1",
            plan_id=None,
            expected_version=0,
            item_mutations=[
                {"content": "One", "proof": "final_response", "status": "in_progress"},
                {"content": "Two", "proof": "final_response", "status": "in_progress"},
            ],
        )


@pytest.mark.asyncio
async def test_run_plan_rehydrates_after_restart(tmp_path) -> None:
    db_path = tmp_path / "runtime_trace.db"
    apply_chain_schema("runtime_trace", db_path)

    first = ControlSessionStore(db_path=db_path)
    await first.initialize()
    created = await first.mutate_run_plan(
        "session-1",
        run_id="run-1",
        plan_id=None,
        expected_version=0,
        required=True,
        item_mutations=[{"content": "Persist me", "proof": "final_response"}],
    )
    await first.shutdown()

    second = ControlSessionStore(db_path=db_path)
    await second.initialize()

    restored = second.current_run_plan("session-1", run_id="run-1")
    assert restored is not None
    assert restored.plan_id == created.plan_id
    assert restored.version == 1
    assert restored.items[0].content == "Persist me"


@pytest.mark.asyncio
async def test_run_plans_are_isolated_by_canonical_run_within_one_session(tmp_path) -> None:
    db_path = tmp_path / "runtime_trace.db"
    apply_chain_schema("runtime_trace", db_path)

    first = ControlSessionStore(db_path=db_path)
    await first.initialize()
    plan_one = await first.mutate_run_plan(
        "session-1",
        run_id="run-1",
        plan_id=None,
        expected_version=0,
        item_mutations=[{"content": "Foreground work", "proof": "final_response"}],
    )
    plan_two = await first.mutate_run_plan(
        "session-1",
        run_id="run-2",
        plan_id=None,
        expected_version=0,
        item_mutations=[{"content": "Independent background work", "proof": "final_response"}],
    )
    await first.shutdown()

    restored = ControlSessionStore(db_path=db_path)
    await restored.initialize()

    assert restored.current_run_plan("session-1", run_id="run-1") == plan_one
    assert restored.current_run_plan("session-1", run_id="run-2") == plan_two


@pytest.mark.asyncio
@pytest.mark.parametrize("damage", [
    "json_remove(plan_json, '$.items[0].proof')",
    "json_set(plan_json, '$.items[0]', null)",
    "json_set(plan_json, '$.items[0].proof', 'unknown')",
    "json_set(plan_json, '$.plan_id', 'unrelated')",
    "json_set(plan_json, '$.required', json('false'))",
])
async def test_invalid_plan_is_isolated_to_its_own_run(tmp_path, damage) -> None:
    db_path = tmp_path / "runtime_trace.db"
    apply_chain_schema("runtime_trace", db_path)
    store = ControlSessionStore(db_path=db_path)
    await store.initialize()
    for run_id in ("damaged", "valid"):
        await store.mutate_run_plan(
            "session", run_id=run_id, plan_id=None, expected_version=0, required=True,
            item_mutations=[{"content": "Explain", "proof": "final_response"}],
        )
    await store.shutdown()
    with sqlite3.connect(db_path) as db:
        db.execute(f"UPDATE run_plans SET plan_json = {damage} WHERE run_id = 'damaged'")

    restarted = ControlSessionStore(db_path=db_path)
    await restarted.initialize()
    assert restarted.current_run_plan("session", run_id="valid").required
    assert restarted.current_run_plan("session", run_id="fresh") is None
    with pytest.raises(RunPlanError):
        restarted.current_run_plan("session", run_id="damaged")
    with pytest.raises(RunPlanError):
        await restarted.cancel_run_plan("session", run_id="damaged")
    with pytest.raises(RunPlanError):
        await restarted.mutate_run_plan(
            "session", run_id="damaged", plan_id=None, expected_version=0,
            item_mutations=[{"content": "Replace", "proof": "final_response"}],
        )
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT version FROM run_plans WHERE run_id = 'damaged'").fetchone() == (1,)


@pytest.mark.asyncio
async def test_full_clear_removes_durable_run_plans(tmp_path) -> None:
    db_path = tmp_path / "runtime_trace.db"
    apply_chain_schema("runtime_trace", db_path)
    store = ControlSessionStore(db_path=db_path)
    await store.initialize()
    await store.mutate_run_plan(
        "session-1",
        run_id="run-1",
        plan_id=None,
        expected_version=0,
        item_mutations=[{"content": "Delete me", "proof": "final_response"}],
    )

    async with store.user_content_clear_boundary():
        assert store.current_run_plan("session-1", run_id="run-1") is None

    with sqlite3.connect(db_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM run_plans").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_run_cancel_marks_owned_plan_and_items_cancelled() -> None:

    store = ControlSessionStore()
    await store.initialize()
    created = await store.mutate_run_plan(
        "session-1",
        run_id="run-1",
        plan_id=None,
        expected_version=0,
        required=True,
        item_mutations=[{"content": "Still running", "proof": "final_response", "status": "in_progress"}],
    )
    await store.cancel_run_plan("session-1", run_id="unrelated")
    assert store.current_run_plan("session-1", run_id="run-1") == created
    await store.cancel_run_plan("session-1", run_id="run-1")
    await store.cancel_run_plan("session-1", run_id="run-1")

    cancelled = store.current_run_plan("session-1", run_id="run-1")
    assert cancelled is not None
    assert cancelled.version == created.version + 1
    assert cancelled.status.value == "cancelled"
    assert cancelled.items[0].status is TodoStatus.CANCELLED


@pytest.mark.asyncio
async def test_unknown_reference_is_rejected_before_durable_terminal_transition():

    store = ControlSessionStore()
    await store.initialize()
    common = dict(session_id="s", run_id="run", required=True)
    created = await store.mutate_run_plan(
        **common, plan_id=None, expected_version=0, item_mutations=[{"content": "Read A.txt", "proof": "file_read", "target": "A.txt"}],
    )
    evidence = [
        ToolExecutionEvidence("file_read", True, "read_only", "read_only", evidence_id="call-a",
                              result={"path": "A.txt", "content": "first"},
                              action_receipts=(ActionReceipt("file", "A.txt", "file_read", True,
                                                             version="v1", complete=True),)),
        ToolExecutionEvidence("todo_write", True, "external_write", "reconcilable", evidence_id="admin"),
        ToolExecutionEvidence("file_read", False, "read_only", "read_only", evidence_id="failed"),
    ]
    verify = PlanEvidence.for_dispatch(evidence, "Read A.txt")
    evidence.append(ToolExecutionEvidence("file_read", True, "read_only", "read_only", evidence_id="late"))

    async def close(refs):
        return await store.mutate_run_plan(
            **common, plan_id=created.plan_id, expected_version=created.version, bind_target=verify.bind_target,
            item_mutations=[{"id": created.items[0].id, "status": "completed", "evidence_refs": refs}],
        )

    for refs in (["unknown"], ["admin"], ["failed"], ["late"], ["call-a", "missing"]):
        with pytest.raises(RunPlanError, match="evidence"):
            await close(refs)
        assert store.current_run_plan("s", run_id="run") == created
    closed = await close(["call-a"])
    assert closed.status.value == "completed" and closed.version == 2
    with pytest.raises(RunPlanError, match="terminal"):
        await store.mutate_run_plan(**common, plan_id=created.plan_id, expected_version=2)


@pytest.mark.asyncio
async def test_session_cancellation_waits_for_the_latest_plan_mutation(tmp_path, monkeypatch):
    import asyncio

    path = tmp_path / "history.db"
    apply_chain_schema("runtime_trace", path)
    store = ControlSessionStore(db_path=path)
    await store.initialize()
    created = await store.mutate_run_plan(
        "s", run_id="r", plan_id=None, expected_version=0,
        item_mutations=[{"content": "Work", "proof": "final_response", "status": "in_progress"}],
    )
    persist = store._persist_run_plan
    entered, proceed = asyncio.Event(), asyncio.Event()

    async def delayed_write(plan):
        if plan.version == created.version + 1:
            entered.set()
            await proceed.wait()
        await persist(plan)

    monkeypatch.setattr(store, "_persist_run_plan", delayed_write)
    mutation = asyncio.create_task(store.mutate_run_plan(
        "s", run_id="r", plan_id=created.plan_id, expected_version=created.version,
        item_mutations=[{"content": "Check the outcome", "proof": "final_response", "status": "pending"}],
    ))
    await asyncio.wait_for(entered.wait(), timeout=2)
    cancel = asyncio.create_task(store.cancel_run_plan("s", run_id="r"))
    await asyncio.sleep(0)
    proceed.set()
    await asyncio.gather(mutation, cancel)
    restored = ControlSessionStore(db_path=path)
    await restored.initialize()
    current = restored.current_run_plan("s", run_id="r")
    assert current is not None and current.version == created.version + 2
    assert current.status.value == "cancelled"
    assert [item.status for item in current.items] == [TodoStatus.CANCELLED] * 2


@pytest.mark.asyncio
async def test_proof_is_declared_once_and_cannot_be_relaxed_to_prose():
    store = ControlSessionStore()
    await store.initialize()
    common = dict(session_id="s", run_id="r")
    with pytest.raises(RunPlanError, match="proof"):
        await store.mutate_run_plan(**common, plan_id=None, expected_version=0,
                                    item_mutations=[{"content": "Read A.txt"}])
    plan = await store.mutate_run_plan(
        **common, plan_id=None, expected_version=0, required=True,
        item_mutations=[{"content": "Descripción libre", "proof": "file_read", "target": "A.txt"}],
    )
    for patch in ({"proof": "final_response"}, {"target": "B.txt"}, {"target": ""}, {"required": False}):
        with pytest.raises(RunPlanError, match="cannot change"):
            await store.mutate_run_plan(**common, plan_id=plan.plan_id, expected_version=plan.version,
                                        item_mutations=[{"id": plan.items[0].id, **patch}])
    with pytest.raises(RunPlanError, match="cannot change"):
        await store.mutate_run_plan(**common, plan_id=plan.plan_id, expected_version=plan.version, required=False)
    assert store.current_run_plan("s", run_id="r") == plan


@pytest.mark.asyncio
async def test_creation_binds_identity_and_plan_cannot_close_over_stale_proof(tmp_path):
    path = tmp_path / "runtime.db"
    apply_chain_schema("runtime_trace", path)
    store = ControlSessionStore(db_path=path)
    await store.initialize()
    task = ToolExecutionEvidence(
        "personal_task_update", True, "external_write", "reconcilable",
        action_receipts=(ActionReceipt("task", "one", "create", True),
                         ActionReceipt("reminder", "one", "create", True)),
    )
    first = await store.mutate_run_plan(
        "s", run_id="r", required=True, plan_id=None, expected_version=0,
        item_mutations=[
            {"content": proof, "proof": proof, "status": "completed", "evidence_refs": [task.evidence_id]}
            for proof in ("task", "reminder")
        ] + [{"content": "Explain", "proof": "final_response"}],
        bind_target=PlanEvidence.for_dispatch([task], "").bind_target,
    )
    assert [item.target for item in first.items] == ["one", "one", ""]
    restored = ControlSessionStore(db_path=path)
    await restored.initialize()
    assert restored.current_run_plan("s", run_id="r") == first
    deleted = ToolExecutionEvidence(
        "personal_task_update", True, "external_write", "reconcilable",
        action_receipts=(ActionReceipt("task", "one", "delete", True),
                         ActionReceipt("reminder", "one", "delete", False)),
    )
    with pytest.raises(RunPlanError, match="evidence"):
        await restored.mutate_run_plan(
            "s", run_id="r", plan_id=first.plan_id, expected_version=first.version,
            item_mutations=[{"id": first.items[-1].id, "status": "completed"}],
            bind_target=PlanEvidence.for_dispatch([task, deleted], "").bind_target,
        )
    assert restored.current_run_plan("s", run_id="r") == first
