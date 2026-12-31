"""Proof declarations are independent of plan descriptions and caller phrasing."""

from dataclasses import replace
import json

from magi.agent.execution.action_binding import ActionReceipt
from magi.agent.execution.evidence import ToolExecutionEvidence
from magi.agent.execution.plan_evidence import PlanEvidence


def page(ref, target="/work/A.txt", *, version="one", start=0, end=5):
    return ToolExecutionEvidence(
        "file_read", True, "read_only", "read_only", evidence_id=ref,
        action_receipts=(ActionReceipt(
            "file", target, "file_read", True, version=version, workspace="/work",
            offset=start, range_end=end, complete=end == 10,
        ),),
    )


def test_cited_file_must_match_target_extent_and_current_revision():
    first, last = page("a"), page("b", start=5, end=10)
    unrelated = page("c", "/work/elsewhere/A.txt", end=10)
    verify = PlanEvidence.for_dispatch([first, last, unrelated], "Write an example about reading.")
    assert verify("file_read", "A.txt", ("a", "b"))
    assert verify("file_excerpt", "./A.txt", (first.evidence_id,))
    assert not verify("tool", "file_read", (first.evidence_id,))
    for refs in [("a",), ("b",), ("c",), ("a", "b", "c"), ("final_response",)]:
        assert not verify("file_read", "A.txt", refs)
    for change in (page("later", version="two"), page("later", end=10, start=6)):
        verify = PlanEvidence.for_dispatch([first, change], "")
        assert not verify("file_read", "A.txt", ("a", "later"))
    changed = ToolExecutionEvidence(
        "file_edit", True, "local_write", "reconcilable", evidence_id="edited",
        action_receipts=(ActionReceipt("save", "/work/A.txt", "file_edit", True, workspace="/work"),),
    )
    verify = PlanEvidence.for_dispatch([first, last, changed], "")
    assert not verify("file_read", "A.txt", ("a", "b"))
    assert verify("save", "A.txt", ("edited",))
    assert not verify("tool", "file_edit", ("edited",))


def test_tool_reference_cannot_change_proof_kind_or_alias_another_call():
    operation = ToolExecutionEvidence(
        "personal_task_update", True, "external_write", "reconcilable", evidence_id="task", tool_call_id="other",
        action_receipts=(ActionReceipt("task", "one", "create", True),
                         ActionReceipt("reminder", "one", "create", False)),
    )
    verify = PlanEvidence.for_dispatch([operation], "Set a reminder")
    assert verify("task", "one", ("task",))
    assert not verify("task", "one", ("other",))
    assert not verify("reminder", "one", ("task",))
    missing = replace(operation, action_receipts=())
    assert not PlanEvidence.for_dispatch([missing], "")("tool", "personal_task_update", ("task",))
    assert not verify("task", "two", ("task",))
    assert verify.bind_target("task", "", ("task",)) == "one"
    assert not verify("task", "", ("task",))
    assert not verify("task", "personal_task_update", ("task",))
    update = replace(operation, evidence_id="new", action_receipts=(ActionReceipt("task", "one", "update", True),))
    latest = PlanEvidence.for_dispatch([operation, update], "")
    assert latest.bind_target("task", "", ("task",)) is None
    assert latest.bind_target("task", "", ("new",)) is None
    assert latest("task", "one", ("new",))
    assert verify("final_response", "", ("task",))
    assert not verify("final_response", "", ("unseen",))
    assert not verify("final_response", "one", ("final_response",))
    assert not PlanEvidence.for_dispatch([operation, replace(operation, tool_call_id="replay")], "")(
        "task", "one", ("task",)
    )


def test_host_exposes_only_eligible_references_and_recorded_targets():
    from magi.agent.execution.function_calling.step_models import FunctionCallingStepState
    from magi.agent.execution.instructions import RunInstructions

    state = FunctionCallingStepState(
        [], "", [], RunInstructions(""), selected_tool_names=["todo_write", "file_read"],
    )
    result = page("bound", end=10)
    message = {"role": "tool", "content": "result"}
    state.observe(result, message)
    first, body = state.messages[-1]["content"].split("\n", 1)
    assert json.loads(first) == {
        "evidence_ref": "bound", "confirmed": [{"proof": "file_read", "target": "/work/A.txt"}],
    }
    assert body == "result"
    state.observe(replace(result, success=False), message)
    assert state.messages[-1] == message
    state.selected_tool_names = ["file_read"]
    state.observe(result, message)
    assert state.messages[-1] == message


def test_model_can_cite_exact_references_even_when_surrounding_text_is_redacted():
    from magi.agent.execution.function_calling.llm import _redact_messages_for_cloud_egress
    from magi.agent.execution.plan_evidence import plan_reference
    from magi.control.run_plan import apply_plan_mutation

    plan = apply_plan_mutation(
        None, session_id="s", run_id="r", plan_id=None, expected_version=0, required=True, status=None,
        item_mutations=[{"content": "Read A.txt", "target": "A.txt", "proof": "file_read"}],
    )
    item = plan.items[0]
    observed = ToolExecutionEvidence(
        "file_read", True, "read_only", "read_only", action_receipts=page("a", end=10).action_receipts,
    )
    # This real epoch in milliseconds can also be mistaken for a card number.
    plan = replace(plan, created_at_ms=1798729140002, items=(replace(item, updated_at_ms=1798729140002),))
    content = plan_reference(observed) + json.dumps(plan.observation()) + "\n4111111111111111"
    assert "1798729140002" not in content
    messages, changed = _redact_messages_for_cloud_egress([{"role": "tool", "content": content}])
    ref, record, protected = messages[0]["content"].splitlines()
    assert changed and protected == "[REDACTED_CARD]"
    assert json.loads(record)["plan_id"] == plan.plan_id
    assert json.loads(record)["items"][0]["id"] == item.id
    assert PlanEvidence.for_dispatch([observed], "")(item.proof, item.target, (json.loads(ref)["evidence_ref"],))
