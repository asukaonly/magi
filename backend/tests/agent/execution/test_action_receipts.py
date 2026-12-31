"""A model supplies instructions and text. Only the host supplies operation evidence."""

from dataclasses import replace

import pytest

from magi.agent.execution.action_binding import ActionReceipt, bind_actions
from magi.agent.execution.action_receipts import current_receipts
from magi.agent.execution.completion_gate import CompletionGate
from magi.agent.execution.completion_policy import CompletionPolicy
from magi.agent.execution.contracts import CompletionOutcome
from magi.agent.execution.evidence import EffectCounts, ToolExecutionEvidence
from magi.agent.execution.function_calling.responses import exhausted_task_outcome
from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.plan_evidence import PlanEvidence
from magi.tools.effect_ledger import ToolEffectState


def test_only_an_inbox_update_advances_the_execution_revision():
    original = RunInstructions("Draft a message.\nDo not send it.", base_revision=3)
    changed = original.append("Send the draft to Lee.")
    assert original.current == original.initial and original.version == 3
    assert changed.version == 4 and changed.count == 2
    assert changed.current == "Send the draft to Lee."
    assert RunInstructions.from_dict(changed.to_dict()) == changed
    assert set(changed.to_dict()) == {"initial", "base_revision", "follow_ups"}


def evaluate(rows, request="", answer=""):
    return CompletionGate().evaluate(
        policy=CompletionPolicy(), instructions=RunInstructions(request), final_response=answer,
        evidence=rows, repair_iterations=0,
    )


@pytest.mark.parametrize(("request_text", "reply"), [
    ("Can you write an example reminder confirmation?", "I set your reminder."),
    ("过5分钟提醒我喝水", "你指的是哪个时区？"),
    ("别发，把这句话翻成英文。", "I sent the message."),
    ("请写一行包含 A.txt 的台词", "我打开了 A.txt。"),
    ("Solo redacta la frase.", "Ya he enviado el mensaje."),
])
def test_a_sentence_has_only_text_evidence(request_text, reply):
    decision = evaluate([], request_text, reply)
    assert decision.outcome is CompletionOutcome.COMPLETE
    assert [row.kind for row in decision.evidence_refs] == ["user_input", "final_response"]
    for kind in ("reminder", "save", "file_read", "send", "task", "schedule"):
        assert not PlanEvidence.for_dispatch([], request_text)(kind, "target", ("final_response",))


def change(key="one", *, ok=True, pending=False):
    return ToolExecutionEvidence(
        "personal_task_update", ok, "external_write", "reconcilable", evidence_id="row-" + key,
        operation_ref=key, effect_state=ToolEffectState.SUCCEEDED if ok else ToolEffectState.FAILED_NO_EFFECT,
        action_receipts=(
            ActionReceipt("task", key, "create", ok),
            ActionReceipt("reminder", key, "create", ok and not pending, pending=pending),
        ),
    )


@pytest.mark.parametrize("answer", ["已设置。", "I couldn't save it.", "?", "请再试一次。"])
def test_failed_operation_cannot_borrow_another_result_or_become_a_repair(answer):
    failed = change(ok=False)
    read = ToolExecutionEvidence("current_time", True, "read_only", "read_only")
    for rows in ([read, failed], [failed, change("other")], [change("other"), failed]):
        decision = evaluate(rows, "Remind me in 5 minutes.", answer)
        assert decision.outcome is CompletionOutcome.BLOCKED and decision.reason_code == "action_failed"
    assert evaluate([failed, change()], answer=answer).outcome is CompletionOutcome.COMPLETE
    assert evaluate([replace(change(), action_receipts=())]).reason_code == "unverified_effect"
    assert evaluate([replace(failed, effect_state=ToolEffectState.UNCERTAIN), change()]).reason_code == "uncertain_effect"
    assert evaluate([replace(failed, effect_state=ToolEffectState.SUCCEEDED)]).reason_code == "failed_after_commit"


def test_authority_denial_is_not_an_effect_or_cleared_by_another_operation():
    denied = replace(
        change(ok=False), error_code="PERMISSION_DENIED", effect_state=None, action_receipts=(),
    )
    assert EffectCounts.collect([denied]) == EffectCounts()
    assert evaluate([denied, change("other")], answer="Done.").reason_code == "action_denied"
    assert evaluate([denied, change()]).outcome is CompletionOutcome.COMPLETE


def test_task_has_its_own_receipt_while_reminder_is_pending_or_superseded():
    pending = change(pending=True)
    assert evaluate([pending]).reason_code == "reminder_pending"
    proof = PlanEvidence.for_dispatch([pending], "")
    assert proof("task", "one", (pending.evidence_id,))
    assert not proof("reminder", "one", (pending.evidence_id,))
    active = replace(change(), evidence_id="confirmed")
    removed = replace(active, evidence_id="delete", action_receipts=(
        ActionReceipt("task", "one", "delete", True), ActionReceipt("reminder", "one", "delete", False),
    ))
    assert evaluate([pending, active]).outcome is CompletionOutcome.COMPLETE
    proof = PlanEvidence.for_dispatch([active, removed], "")
    assert not proof("reminder", "one", ("confirmed",))
    assert proof("task", "one", ("delete",))


def test_budget_receipt_distinguishes_attempts_from_actual_changes():
    helper = ToolExecutionEvidence("current_time", True, "read_only", "read_only")
    bookkeeping = ToolExecutionEvidence(
        "todo_write", True, "external_write", "reconcilable", effect_state=ToolEffectState.SUCCEEDED,
    )
    failed = [helper, bookkeeping, change(ok=False)]
    assert EffectCounts.collect(failed) == EffectCounts(failed_no_effect=1)
    outcome = exhausted_task_outcome(user_input="Remind me", evidence=failed, iteration=3, failures=[])
    assert outcome.delivery_status == "none"
    outcome = exhausted_task_outcome(user_input="Remind me", evidence=[*failed, change("two")], iteration=4, failures=[])
    assert outcome.partially_delivered and outcome.effects.applied == 1
    unknown = replace(change("two"), effect_state=ToolEffectState.UNCERTAIN)
    outcome = exhausted_task_outcome(user_input="Remind me", evidence=[*failed, unknown], iteration=4, failures=[])
    assert outcome.delivery_status == "uncertain" and outcome.effects.uncertain == 1


def test_independent_send_requires_distinct_local_and_remote_identity():
    def sent(ref, local, remote):
        return ToolExecutionEvidence(
            "send_message", True, "external_write", "non_idempotent", evidence_id=ref,
            action_receipts=(ActionReceipt("send", "Lee", "send_message", True,
                                           delivery_key=local, remote_key=remote),),
        )

    rows = [sent("a", "k1", "r1"), sent("b", "k2", "r1"), sent("c", "k1", "r2"), sent("d", "k3", "r3")]
    assert [entry.evidence_id for _, entry in current_receipts(rows, None)] == ["a", "d"]
    proof = PlanEvidence.for_dispatch(rows, "")
    assert proof("send", "Lee", ("a",)) and proof("send", "Lee", ("d",))
    assert not proof("send", "Lee", ("b",))
    assert not proof("send", "Lee", ("c",))
    assert not proof("send", "Bob", ("d",))


def test_source_truncation_never_confirms_a_whole_attachment():
    data = {
        "attachment": {"attachment_id": "a", "original_name": "A.txt"}, "content_kind": "text",
        "version": "rev", "offset": 0, "total_chars": 2, "text": "你好", "is_complete": True,
    }
    for clipped in [False, True]:
        rows = bind_actions(
            "read_chat_attachment", {"attachment_id": "a"}, success=True, result={**data, "source_truncated": clipped},
            user_id="owner", session_id="s", turn_id="turn", workspace=None,
        )
        item = ToolExecutionEvidence("read_chat_attachment", True, "read_only", "read_only", action_receipts=rows)
        proof = PlanEvidence.for_dispatch([item], "")
        assert proof("attachment", "a", (item.evidence_id,)) is not clipped
        assert not proof("attachment", "A.txt", (item.evidence_id,))


@pytest.mark.asyncio
async def test_full_file_proof_requires_every_displayed_range_from_one_revision(tmp_path):
    from magi.agent.execution.function_calling.postprocessor import FunctionCallingPostprocessor
    from magi.agent.execution.function_calling.types import ToolCallResult
    from magi.tools.builtin.file_read_tool import FileReadTool
    from magi_plugin_sdk.capability_tools import CapabilityContext

    path = tmp_path / "A.txt"
    path.write_bytes(("🙂\r\n" * 380).encode())
    context = CapabilityContext(agent_id="chat", workspace=str(tmp_path))
    formatter = FunctionCallingPostprocessor(max_payload_chars=512)

    async def read(offset):
        args = {"path": str(path), "offset": offset}
        result = await FileReadTool().execute(args, context)
        assert result.success and result.data["is_complete"]
        actions = bind_actions(
            "file_read", args, success=True, result=result.data, user_id="owner", session_id="s", turn_id="turn", workspace=str(tmp_path),
        )
        call = ToolCallResult(f"call-{offset}", "file_read", True, data=result.data, action_receipts=actions)
        projection = formatter.project_tool_result("file_read", call, evidence_ref="body")
        item = ToolExecutionEvidence(
            tool_name="file_read", success=True, effect_class="read_only", replay_policy="read_only",
            action_receipts=projection.receipts, tool_call_id=call.tool_call_id,
        )
        return ToolExecutionEvidence.from_dict(item.to_dict())

    def complete(rows, refs=None):
        return PlanEvidence.for_dispatch(rows, "")(
            "file_read", "A.txt", refs or tuple(page.evidence_id for page in rows),
        )

    first = await read(0)
    assert not complete([first])
    pages = [first]
    while not pages[-1].action_receipts[0].complete:
        assert len(pages) < 20
        pages.append(await read(pages[-1].action_receipts[0].range_end))
    assert len(pages) >= 3
    assert not complete(pages[-1:])
    assert not complete([pages[0], *pages[2:]])
    assert not complete(pages, (pages[-1].tool_call_id,))
    assert complete(pages) and complete(list(reversed(pages)))
    path.write_bytes(b"y" * path.stat().st_size)
    assert not complete([*pages[:-1], await read(pages[-1].action_receipts[0].offset)])


@pytest.mark.parametrize("refs", [["a"], ["a", "b"]])
@pytest.mark.parametrize("proof", ["send", "save", "task", "reminder", "schedule"])
def test_two_operations_cannot_reuse_one_receipt_even_for_the_same_target(proof, refs):
    from magi.control.run_plan import RunPlanError, apply_plan_mutation

    item = {"content": "Operation", "proof": proof, "target": "one", "status": "completed"}
    plan = dict(
        current=None, session_id="s", run_id="r", plan_id=None, expected_version=0, required=True, status=None,
    )
    with pytest.raises(RunPlanError, match="receipt"):
        apply_plan_mutation(**plan, item_mutations=[
            {**item, "evidence_refs": ["a"]}, {**item, "evidence_refs": refs},
        ])
    assert len(apply_plan_mutation(**plan, item_mutations=[
        {**item, "evidence_refs": ["a"]}, {**item, "evidence_refs": ["b"]},
    ]).items) == 2
