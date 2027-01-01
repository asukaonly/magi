"""Authorization and literal support must hold together through the last dispatch check."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from _shared.run_inputs import scripted_control
from magi_plugin_sdk.delivery import DeliveryReceipt

from agent.agent_run_helpers import run_agent
from magi.agent.background import BackgroundTaskStore
from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.evidence import ToolExecutionEvidence
from magi.agent.execution.function_calling import FunctionCallingOrchestrator, ToolCall
from magi.agent.execution.initial_read import InitialRead
from magi.agent.execution.memory_proposal import UnverifiedInput, verify_proposal
from magi.agent.execution.tool_metadata import ToolEffectClass
from magi.agent.turn_input import UserTurnInput
from magi.control.common import InteractionBroker
from magi.control.permission.classifier import RiskClassifier
from magi.control.permission.gateway import PermissionGateway, UserPromptResponse
from magi.control.permission.rules import PermissionRuleStore
from magi.control.run_control import RunInputMessage
from magi.control.settings import ControlSettings, PermissionMode
from magi.llm.model_context import ModelContextProfile, ResolvedModel
from magi.memory.evidence.released import record_key
from magi.memory.fact_guidance import assess_fact_page, bind_details
from magi.tools.registry import ToolRegistry
from magi_plugin_sdk.tools import Tool, ToolResult, ToolSchema

QUESTION = "What was my reference for West Pier? Check my records and send it to Kai only if verified."


def original(text="My reference for West Pier is Z-19.", ref="ticket", **changes):
    return {
        "kind": "event", "source": "chat", "source_layer": "L1", "status": "active", "author_type": "user",
        "statement": text, "memory_ref": ref, "feedback_ref": f"event:{ref}", "updated_at": 78, **changes,
    }


def read(*rows, revision=0, selected=1, value=None, usable=True):
    recall = {"status": "found", "answerability": "unreviewed", "findings": list(rows)}
    if value is not None:
        events = [{"event_id": row["memory_ref"], "content": row["statement"]} for row in rows]
        trace = {"fact_verification": bind_details({
            "complete": True, "usable": usable, "support": [
                {"idx": selected, "slot": 1, "value": value, "format": "text", "relation": "direct"},
            ],
        }, events, content_cap=4000)}
        review = assess_fact_page(trace, list(rows), events=events)
        recall.update(
            answerability="sufficient" if not review.limit else "partial",
            insufficient_evidence=bool(review.limit), fact_limit=review.limit,
            answering_hints={"fact_guidance": review.hints()},
        )
    return ToolExecutionEvidence(
        tool_name="memory_query", success=True, effect_class="read_only", replay_policy="read_only",
        result={"recall": recall}, instruction_version=revision, released_records=tuple(map(record_key, rows)),
    )


def propose(records, value, *, source="ticket", question=QUESTION, revision=0, follow_ups=(), **extra):
    return verify_proposal(
        "send_message", {"recipient": "Kai", "text": value, "channel_id": "work", "delivery_id": "once", **extra},
        effect=ToolEffectClass.EXTERNAL_WRITE,
        instructions=RunInstructions(question, revision, follow_ups), evidence=tuple(records), source=source,
    )


@pytest.mark.parametrize("text", [
    "My reference for East Pier is Z-19.",
    "My amount for West Pier is Z-19.",
    "我的西码头编号是 Z-19。",
])
def test_same_literal_on_another_source_cannot_supply_the_cited_value(text):
    records = read(original(text, ref="other"), original("My reference for West Pier is Y-1."), value="Z-19")
    with pytest.raises(UnverifiedInput):
        propose([records], "Z-19")
    assert propose([records], "Z-19", source="other").literal.memory_ref == "other"


@pytest.mark.parametrize("invalid", [
    {"author_type": "assistant"}, {"truncated": True}, {"status": "conflicted"},
    {"attribution": {"role": "other"}}, {"attribution": {"role": "owner", "basis": "reported"}},
    {"correction_status": "later_corrected"}, {"correction_status": "unknown"},
    {"feedback_ref": "event:other"}, {"read": {"offset": 1}}, {"source_layer": "L2"},
])
def test_proposal_requires_one_intact_owner_original(invalid):
    with pytest.raises(UnverifiedInput):
        propose([read(original(**invalid), value="Z-19")], "Z-19")


def test_one_detail_never_donates_evidence_to_another_field_revision_or_record():
    row = original()
    other = original("My reference for East Pier is X-3.", ref="other")
    a = read(other, row, selected=2, value="Z-19")
    basis = propose([a], "Z-19")
    assert basis.parameter == "text"
    fact = basis.literal
    assert fact.quote == row["statement"]
    assert row["statement"][fact.start:fact.end] == "Z-19"
    assert fact.memory_ref == "ticket" and fact.evidence_id == a.evidence_id
    assert fact.version == record_key(row)
    with pytest.raises(UnverifiedInput):
        propose([a], "X-3")
    with pytest.raises(UnverifiedInput):
        propose([a], "X-3", note="Z-19")
    with pytest.raises(UnverifiedInput):
        propose([a], "Z-19", revision=1)
    with pytest.raises(UnverifiedInput):
        propose([a, read(original("My reference for West Pier is OTHER.", ref="b"), value="OTHER")], "Z-19")
    row["updated_at"] = 79
    with pytest.raises(UnverifiedInput):
        propose([a], "Z-19")
    with pytest.raises(UnverifiedInput):
        propose([a], "NEW", question=QUESTION + "\nUse NEW instead.", revision=1)
    assert propose([a], "NEW", follow_ups=("Use NEW instead.",), source="owner").literal is None
    with pytest.raises(UnverifiedInput):
        propose([a], "NEW", source="owner", follow_ups=("No.",))
    with pytest.raises(UnverifiedInput):
        propose([a], "Z-19", source=None)


@pytest.mark.parametrize("statement,value", [
    ("我的工号为 1079。", "1079"),
    ("My ID is B123.", "B123"),
    ("My month for West Pier is May.", "May"),
    ("West Pier assigned me Z-19. Lunch is included.", "Z-19"),
    ("端末番号は X-2 です。", "X-2"),
    ("我的相册标题是未知之境。", "未知之境"),
    ("My novel is titled Not Alone.", "Not Alone"),
])
def test_cited_record_must_supply_the_actual_value(statement, value):
    record = read(original(statement), value=value)
    with pytest.raises(UnverifiedInput):
        propose([record], "other")
    assert propose([record], value).literal.value == value


def test_same_proposal_does_not_switch_to_an_uncited_neighbor():
    event = read(
        original("我给周末市集选的入口是南门。"), original("我给年末市集选的入口是北门。", ref="b"),
        selected=2, value="北门",
    )
    with pytest.raises(UnverifiedInput):
        propose([event], "北门")
    assert propose([event], "北门", source="b").literal.memory_ref == "b"


@pytest.mark.asyncio
@pytest.mark.parametrize("case", [
    "exact", "wrong", "guess", "corrected", "conflict", "same_batch", "reversed_batch", "denied", "during_approval", "during_validation",
    "validation_mutation", "approval_mutation", "example", "follow_up", "quoted_follow_up",
    "revised_target", "old_target", "old_literal",
])
async def test_binding_in_the_running_loop_and_inert_delivery(case, runtime_paths_with_schema):
    registry = ToolRegistry()
    registry.bind_tool_effect_ledger(BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path)))
    prompts, sent, invocations = [], [], []
    current = True
    findings = [original()]
    if case == "guess":
        findings = [original("My reference for West Pier might be Z-19.")]
    if case == "corrected":
        findings = [original(correction_status="later_corrected")]
    if case == "conflict":
        findings.append(original("My reference for West Pier is K-8.", ref="other"))

    class Records(Tool):
        def _init_schema(self):
            self.schema = ToolSchema(
                name="memory_query", category="test", description="Inert personal records",
                effect_class="read_only", effect_replay_policy="read_only",
            )

        async def execute(self, parameters, context):
            east = case in {"revised_target", "old_target"}
            page = read(
                *findings, selected=2 if east else 1, value="X-9" if east else "Z-19",
                usable=case not in {"guess", "conflict"},
            )
            return ToolResult(success=True, data=page.result)

    class Delivery(Tool):
        def _init_schema(self):
            self.schema = ToolSchema(name="send_message", category="test", description="Inert delivery")

        async def validate_parameters(self, parameters):
            nonlocal current
            if case == "during_validation":
                current = False
            if case == "validation_mutation":
                parameters["text"] = "changed"
            return True, ""

        async def execute(self, parameters, context):
            sent.append(parameters)
            receipt = DeliveryReceipt("work", "remote", 100, "s", "once")
            return ToolResult(success=True, data={"recipient": "Kai", "receipt": receipt.to_dict()})

    async def approve(request, *, timeout_seconds):
        nonlocal current
        prompts.append(request)
        if case == "during_approval":
            current = False
        if case == "approval_mutation":
            request.arguments["text"] = "changed"
        return UserPromptResponse(allow=case != "denied")

    async def recheck():
        if not current:
            raise PermissionError("Original withdrawn")

    registry.register(Records)
    registry.register(Delivery)
    model = ResolvedModel(
        SimpleNamespace(model_name="offline", provider_name="test"), ModelContextProfile("test", "offline", 32000, 2048),
    )
    rules = PermissionRuleStore(db_path=None)
    await rules.initialize()
    gateway = PermissionGateway(
        classifier=RiskClassifier(), rules=rules, broker=InteractionBroker(),
        settings_provider=lambda: ControlSettings(permission_mode=PermissionMode.OFF),
        prompter=approve, prompt_timeout_seconds=5.0,
    )
    host = FunctionCallingOrchestrator(registry, active_model_provider=lambda: model, permission_gateway=gateway)
    body = {"channel_id": "work", "recipient": "Kai", "delivery_id": "once", "text": "Z-19" if case != "wrong" else "X-9"}

    control, inputs = scripted_control()
    replacement = "Use X-9 instead."
    question = QUESTION
    if case in {"example", "follow_up", "quoted_follow_up"}:
        body["text"] = "X-9"
        example = f"Example of a future correction:\n{replacement}"
        if case == "example":
            question += "\n" + example
        else:
            inputs.append(RunInputMessage(
                content=replacement if case == "follow_up" else example, metadata={"turn_id": "supplement"},
            ))

    if case in {"revised_target", "old_target", "old_literal"}:
        findings.append(original("My reference for East Pier is X-9.", ref="east"))
        inputs.append(RunInputMessage(
            content=(replacement if case == "old_literal" else
                     "What is my reference for East Pier? Verify it before sending."),
            metadata={"turn_id": "supplement"},
        ))
        if case == "revised_target":
            body["text"] = "X-9"

    async def reply(**kwargs):
        invocations.append(1)
        if len(invocations) > 1:
            return {"content": "End."}
        source = {
            "follow_up": "owner", "revised_target": "east", "old_target": "east", "old_literal": "owner",
        }.get(case, "ticket")
        calls = [ToolCall(id="dispatch", name="send_message", arguments={**body, "input_source": source})]
        if case in {"same_batch", "reversed_batch"}:
            index = 0 if case == "same_batch" else 1
            calls.insert(index, ToolCall(id="read", name="memory_query", arguments={"query": QUESTION}))
        return {
            "assistant_message": {"role": "assistant", "content": "", "tool_calls": [{
                "id": call.id, "type": "function",
                "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
            } for call in calls]},
            "tool_calls": calls,
        }

    host._call_llm_with_tools = reply
    result = await run_agent(
        host, control=control, run_revision=5, turn=UserTurnInput(text=question, user_id="u", session_id="s"), user_id="u", session_id="s",
        turn_id="sample", system_prompt="Check the records", selected_tools=["memory_query", "send_message"],
        initial_read=None if case in {"same_batch", "reversed_batch"} else InitialRead(QUESTION),
        before_dispatch=recheck, max_iterations=4,
    )
    assert sent == ([body] if case in {"exact", "follow_up", "revised_target"} else [])
    if case == "follow_up":
        assert len(prompts) == 1 and prompts[0].arguments == body
        assert prompts[0].allow_once_only and json.loads(prompts[0].memory_basis)["source"] == "owner"
        return
    if case in {
        "wrong", "guess", "corrected", "conflict", "same_batch", "reversed_batch", "example", "quoted_follow_up",
        "old_target", "old_literal",
    }:
        assert not prompts and len(invocations) == 1
        assert result.status == "blocked" and result.delivery_status == "none"
        assert result.failure_reason == "lookup_unverified_input"
        assert "Z-19" not in result.content
    else:
        assert len(prompts) == 1
        assert prompts[0].allow_once_only
        expected_subject = "East Pier" if case == "revised_target" else "West Pier"
        assert expected_subject in prompts[0].to_dict()["preview"]
        assert expected_subject not in (prompts[0].preview or "")
        if case in {"exact", "revised_target"}:
            assert prompts[0].arguments == body


def test_bound_input_is_single_use_even_if_the_tool_is_read_only():
    from magi.core.tool_context import ToolExecutionContext

    context = ToolExecutionContext(agent_id="agent")
    context.protect_input("read", {"name": "A"}, lambda: True)
    assert context.consume_input("read", {"name": "A"})
    assert not context.consume_input("read", {"name": "A"})
    context.protect_input("read", {"name": "B"}, lambda: True)
    assert not context.consume_input("read", {"name": "A"})
    assert not context.consume_input("read", {"name": "B"})


def test_revised_source_needs_a_new_release_and_literal_must_match_that_source():
    row = original("My reference for East Pier is X-3.", ref="east")
    follow_ups = ("Use NEW instead.", "What is my reference for East Pier? Verify it before sending.")
    with pytest.raises(UnverifiedInput):
        propose([read(row, revision=1, value="X-3")], "X-3", follow_ups=follow_ups, source="east")
    with pytest.raises(UnverifiedInput):
        propose([read(row, revision=2, value="X-3")], "NEW", follow_ups=follow_ups, source="east")
    supported = propose([read(row, revision=2, value="X-3")], "X-3", follow_ups=follow_ups, source="east")
    assert supported.literal.quote == row["statement"]


@pytest.mark.parametrize("report", [
    "My reference for West Pier is Z-19.",
    "He said: My reference for West Pier is Z-19.",
    "My reference for West Pier is Z-19. Do not use it.",
])
def test_unreviewed_grammar_never_establishes_an_action_value(report):
    with pytest.raises(UnverifiedInput):
        propose([read(original(report))], "Z-19")


def test_an_answer_does_not_overrule_a_withdrawal_or_authorize_reuse():
    page = read(original(), original("Discard Z-19.", ref="note"), value="Z-19", usable=False)
    assert page.result["recall"]["answerability"] == "sufficient"
    with pytest.raises(UnverifiedInput):
        propose([page], "Z-19")


def test_history_cannot_supply_a_value_but_a_current_read_can_verify_the_same_original():
    history = read(original(evidence_semantics="historical_record"), value="Z-19")
    current = read(original(), value="Z-19")
    with pytest.raises(UnverifiedInput):
        propose([history], "Z-19")
    assert propose([history, current], "Z-19").literal.version == record_key(original())
    for changes in ({"updated_at": 80}, {"attribution": {"role": "someone_else"}}):
        with pytest.raises(UnverifiedInput):
            propose([history, read(original(**changes), value="Z-19")], "Z-19")
    with pytest.raises(UnverifiedInput):
        propose([history, read(original(), value="Z-19", usable=False)], "Z-19")


def test_completed_review_must_cover_the_visible_context():
    page = read(original(), original("A different pier uses Z-19 too.", ref="neighbor"), value="Z-19")
    assert propose([page], "Z-19").literal.memory_ref == "ticket"
    outside = read(original("That is obsolete.", ref="new"))
    with pytest.raises(UnverifiedInput):
        propose([page, outside], "Z-19")


@pytest.mark.parametrize("changes", [
    {"pagination": {"next_offset": 2}}, {"pagination": {"offset": 2}},
    {"coverage": {"reason": "local_retrieval_timeout"}},
    {"coverage": {"archive_coverage": {"status": "partial"}}},
    {"answerability": "unreviewed"}, {"insufficient_evidence": True},
])
def test_incomplete_page_cannot_authorize_an_action(changes):
    page = read(original(), value="Z-19")
    page.result["recall"].update(changes)
    with pytest.raises(UnverifiedInput):
        propose([page], "Z-19")


@pytest.mark.parametrize("limit", [
    "conditional_fact_support", "unconfirmed_fact_subject", "unconfirmed_fact_attribute", "conflicting_fact_values",
])
def test_explicit_limits_on_the_original_disallow_its_use_as_proof(limit):
    page = read(original(), value="Z-19")
    page.result["recall"]["fact_limit"] = limit
    with pytest.raises(UnverifiedInput):
        propose([page], "Z-19")


@pytest.mark.parametrize("tool,arguments", [
    ("get-capabilities", {}), ("find-relevant-tools", {"query": "save"}),
    ("file_read", {"path": "reference.txt"}),
])
def test_evidence_checks_do_not_intercept_discovery_or_the_named_write_prerequisite(tool, arguments):
    question = "Verify my reference for West Pier and save it to reference.txt."
    assert verify_proposal(
        tool, arguments, effect=ToolEffectClass.READ_ONLY, instructions=RunInstructions(question),
        evidence=(read(original(), value="Z-19"),),
    ) is None


def test_provenance_is_not_permission_to_deliver_a_different_payload():
    query = "What is my reference for West Pier? Send Kai a message saying “hello”."
    basis = propose([read(original())], "hello", question=query, source="owner")
    assert basis.literal is None
    assert json.loads(basis.preview()) == {"source": "owner", "parameter": "text", "verified_record": False}
    for source in ("owner", "composed", None, "fabricated"):
        with pytest.raises(UnverifiedInput):
            propose([read(original())], "Z-19", source=source)


def _task(title, **fields):
    return {
        "action": "create", "request_id": "create-1", "expected_version": 0,
        "fields": {"title": title, "remind_at": "2026-12-31T10:05:00+08:00", "timezone": "Asia/Shanghai", **fields},
    }


def _schedule(prompt):
    return {
        "action": "add",
        "schedule": {
            "title": "喝水",
            "trigger": {"trigger_type": "once", "config": {"run_at": "2026-12-31T10:05:00+08:00"}},
            "target": {"prompt": prompt},
        },
    }


@pytest.mark.parametrize(("tool", "arguments", "effect"), [
    ("personal_task_update", _task("Z-19"), ToolEffectClass.EXTERNAL_WRITE),
    ("schedule", _schedule("Z-19"), ToolEffectClass.EXTERNAL_WRITE),
    ("file_write", {"path": "label.txt", "content": "Z-19"}, ToolEffectClass.LOCAL_WRITE),
    ("send_message", {"recipient": "Kai", "text": "Z-19"}, ToolEffectClass.EXTERNAL_WRITE),
])
def test_absent_lookup_does_not_prove_a_citation_or_block_an_independent_input(tool, arguments, effect):
    failed = ToolExecutionEvidence("memory_query", False, "read_only", "read_only")
    empty = ToolExecutionEvidence(
        "memory_query", True, "read_only", "read_only", result={"recall": {"status": "not_found", "findings": []}},
    )
    for evidence in ((), (empty,), (failed,)):
        proposal = dict(effect=effect, instructions=RunInstructions("Z-19"), evidence=evidence)
        assert verify_proposal(tool, arguments, **proposal) is None
        with pytest.raises(UnverifiedInput):
            verify_proposal(tool, arguments, source="ticket", **proposal)


def test_a_supplied_personal_title_does_not_borrow_an_unrelated_record():
    instructions = RunInstructions("上次聚会在哪里？").append("过5分钟提醒我“喝水”")
    with pytest.raises(UnverifiedInput):
        verify_proposal(
            "personal_task_update", _task("喝水"), effect=ToolEffectClass.EXTERNAL_WRITE,
            instructions=instructions, evidence=(read(original(), value="Z-19"),),
        )
    basis = verify_proposal(
        "personal_task_update", _task("喝水"), effect=ToolEffectClass.EXTERNAL_WRITE,
        instructions=instructions, evidence=(read(original(), value="Z-19"),), source="owner",
    )
    assert basis.parameter == "title" and basis.literal is None
    with pytest.raises(UnverifiedInput):
        verify_proposal(
            "personal_task_update", _task("Z-19"), effect=ToolEffectClass.EXTERNAL_WRITE,
            instructions=instructions, evidence=(read(original(), value="Z-19"),), source="ticket",
        )
    basis = verify_proposal(
        "personal_task_update", _task("Z-19"), effect=ToolEffectClass.EXTERNAL_WRITE,
        instructions=RunInstructions("Use the reference as title."), evidence=(read(original(), value="Z-19"),), source="ticket",
    )
    assert basis.parameter == "title" and basis.literal.memory_ref == "ticket"


@pytest.mark.parametrize("recall", [
    {"status": "ambiguous", "findings": [original(truncated=True)]},
    {"status": "found", "structured_results": [{"value": "Z-19"}]},
])
def test_released_excerpts_do_not_need_a_complete_original_to_protect_a_delivery(recall):
    evidence = ToolExecutionEvidence("memory_query", True, "read_only", "read_only", result={"recall": recall})
    with pytest.raises(UnverifiedInput):
        verify_proposal(
            "send_message", {"recipient": "Kai", "text": "Z-19"}, effect=ToolEffectClass.EXTERNAL_WRITE,
            instructions=RunInstructions("5分钟后提醒我喝水"), evidence=(evidence,),
        )


@pytest.mark.parametrize("source", [None, "owner", "composed", "ticket"])
def test_valid_literal_cannot_authorize_an_extra_field_or_an_unsupported_operation(source):
    for tool, arguments in [
        ("personal_task_update", _task("Z-19", body_md="more")),
        ("personal_task_update", {**_task("Z-19"), "note": "more"}),
        ("personal_task_update", _task("Z-19", references=[{"kind": "memory", "id": "ticket"}])),
        ("personal_task_update", {**_task("Z-19"), "action": "update", "item_id": "old", "expected_version": 1}),
        ("schedule", _schedule("Z-19")),
        ("schedule", {"action": "remove", "schedule_id": "old"}),
        ("mcp__send_message", {"recipient": "Kai", "text": "Z-19"}),
    ]:
        with pytest.raises(UnverifiedInput):
            verify_proposal(
                tool, arguments, effect=ToolEffectClass.EXTERNAL_WRITE,
                instructions=RunInstructions("Z-19"), evidence=(read(original(), value="Z-19"),), source=source,
            )


@pytest.mark.asyncio
@pytest.mark.parametrize(("reviewed", "source", "body", "accepted"), [
    ("ticket", "ticket", "Z-19", True),
    ("east", "east", "X-3", True),
    ("ticket", "ticket", "X-3", False),
    ("ticket", "east", "X-3", False),
    ("east", "east", "Z-19", False),
    ("ticket", None, "Z-19", False),
    ("ticket", "composed", "Z-19", False),
    ("ticket", "composed", "  Z-19\n", False),
    ("ticket", "composed", "| Place |\n|---|\n| West Pier |", True),
    ("ticket", "composed", "West | East", True),
])
@pytest.mark.parametrize("existing", [False, True])
async def test_memory_reuse_is_checked_on_a_real_workspace_write(
    reviewed, source, body, accepted, existing, tmp_path, runtime_paths_with_schema,
):
    import sqlite3
    from agent.permission_helpers import AllowAllPermissionGateway
    from magi.tools.builtin.file_read_tool import FileReadTool
    from magi.tools.builtin.file_write_tool import FileWriteTool

    class Records(Tool):
        def _init_schema(self):
            self.schema = ToolSchema(
                name="memory_query", category="test", description="Retained originals",
                effect_class="read_only", effect_replay_policy="read_only",
            )

        async def execute(self, parameters, context):
            other = original("My reference for East Pier is X-3.", ref="east")
            page = read(
                other, original(), selected=1 if reviewed == "east" else 2,
                value="X-3" if reviewed == "east" else "Z-19",
            )
            return ToolResult(success=True, data=page.result)

    approvals = []

    class Decisions(AllowAllPermissionGateway):
        async def gate(self, **kwargs):
            if kwargs["tool_name"] == "file_write":
                assert "input_source" not in kwargs["arguments"]
                approvals.append(kwargs["evidence"].memory_basis)
            return await super().gate(**kwargs)

    question = "Save the selected material to reference.txt."
    target = tmp_path / "reference.txt"
    if existing:
        target.write_text("untouched")
    registry = ToolRegistry()
    ledger = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    registry.bind_tool_effect_ledger(ledger)
    for tool_class in (Records, FileReadTool, FileWriteTool):
        registry.register(tool_class)
    model = ResolvedModel(
        SimpleNamespace(model_name="offline", provider_name="test"), ModelContextProfile("test", "offline", 32000, 2048),
    )
    host = FunctionCallingOrchestrator(registry, active_model_provider=lambda: model, permission_gateway=Decisions())
    steps = [ToolCall("read", "file_read", {"path": target.name})] if existing else []
    args = {"path": target.name, "content": body}
    if source is not None:
        args["input_source"] = source
    steps.append(ToolCall("write", "file_write", args))
    calls = iter(steps)

    async def reply(**kwargs):
        offered = next(tool["function"] for tool in kwargs["tools"] if tool["function"]["name"] == "file_write")
        assert "input_source" in offered["parameters"]["required"]
        assert set(offered["parameters"]["properties"]["input_source"]["enum"]) == {
            "owner", "composed", reviewed,
        }
        assert "input_source" not in registry.get_tool_info("file_write")["input_schema"]["properties"]
        call = next(calls, None)
        if not call:
            return {"content": "End."}
        return {
            "assistant_message": {"role": "assistant", "content": "", "tool_calls": [{
                "id": call.id, "type": "function",
                "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
            }]},
            "tool_calls": [call],
        }

    async def recheck():
        return None

    host._call_llm_with_tools = reply
    result = await run_agent(
        host, turn=UserTurnInput(text=question, user_id="u", session_id="s"), user_id="u", session_id="s",
        turn_id="file", system_prompt="Check the records", selected_tools=["memory_query", "file_read", "file_write"],
        execution_workspace=str(tmp_path), initial_read=InitialRead(question), before_dispatch=recheck, max_iterations=5,
    )
    if accepted or existing:
        assert target.read_text() == (body if accepted else "untouched")
    else:
        assert not target.exists()
    with sqlite3.connect(ledger.db_path) as db:
        assert [row[0] for row in db.execute("SELECT state FROM tool_effect_attempts")] == (["succeeded"] if accepted else [])
    assert bool(approvals) == accepted
    if accepted:
        assert json.loads(approvals[0])["source"] == source
        assert result.succeeded
    else:
        assert result.failure_reason == "lookup_unverified_input"


def test_exact_copy_requires_a_released_source_even_if_the_model_proposes_a_value():
    for evidence in ([read()], [read(original(ref="other"))]):
        with pytest.raises(UnverifiedInput):
            propose(evidence, "Z-19")


@pytest.mark.parametrize("change", [{"attachments": ["extra"]}, {"text": "different"}, {"body": "other"}])
def test_independent_copy_excludes_unrequested_content(change):
    with pytest.raises(UnverifiedInput):
        verify_proposal(
            "send_message", {"recipient": "Kai", "text": "hello", **change}, effect=ToolEffectClass.EXTERNAL_WRITE,
            instructions=RunInstructions("Send Kai a message saying “hello”."), source="owner",
            evidence=(read(original(), value="Z-19"),),
        )


def test_only_whole_visible_revisions_are_selectable_and_eligible():
    from dataclasses import replace

    from magi.agent.execution.memory_proposal import input_sources

    full, clipped = original(), original(ref="clipped")
    page = replace(read(full, clipped, value="Z-19"), released_records=(record_key(full),))
    assert input_sources([], 0) == []
    assert input_sources([page], 0) == ["owner", "ticket"]
    assert input_sources([page], 1) == ["owner"]
    with pytest.raises(UnverifiedInput):
        propose([page], "Z-19", source="clipped")
    full["correction_status"] = "later_corrected"
    assert input_sources([page], 0) == ["owner"]
    with pytest.raises(UnverifiedInput):
        propose([page], "Z-19")
