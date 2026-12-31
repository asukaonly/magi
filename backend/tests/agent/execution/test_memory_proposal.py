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
from magi.tools.registry import ToolRegistry
from magi_plugin_sdk.tools import Tool, ToolResult, ToolSchema

QUESTION = "What was my reference for West Pier? Check my records and send it to Kai only if verified."


def original(text="My reference for West Pier is Z-19.", ref="ticket", **changes):
    return {
        "kind": "event", "source": "chat", "source_layer": "L1", "status": "active", "author_type": "user",
        "statement": text, "memory_ref": ref, "feedback_ref": f"event:{ref}", "updated_at": 78, **changes,
    }


def read(*rows, revision=0):
    return ToolExecutionEvidence(
        tool_name="memory_query", success=True, effect_class="read_only", replay_policy="read_only",
        result={"recall": {"status": "found", "answerability": "unreviewed", "findings": list(rows)}},
        instruction_version=revision, released_records=tuple(map(record_key, rows)),
    )


def propose(records, value, *, question=QUESTION, revision=0, follow_ups=(), tool="make_mockup", **extra):
    return verify_proposal(
        tool, {"label": value, **extra}, effect=ToolEffectClass.READ_ONLY,
        instructions=RunInstructions(question, revision, follow_ups), evidence=tuple(records),
    )


@pytest.mark.parametrize("text", [
    "My reference for East Pier is Z-19.",
    "My amount for West Pier is Z-19.",
    "My sister's reference for West Pier is Z-19.",
    "My reference for West Pier might be Z-19.",
    "My reference for West Pier is Z-19. That was revoked.",
    "My reference for West Pier is Z-19. My reference for West Pier is Y-15.",
    "Someone said: My reference for West Pier is Z-19.",
    "我的西码头编号是 Z-19。",
])
def test_coincidental_literal_does_not_authorize_a_parameter(text):
    with pytest.raises(UnverifiedInput):
        propose([read(original(text))], "Z-19")


@pytest.mark.parametrize("invalid", [
    {"author_type": "assistant"}, {"truncated": True}, {"status": "conflicted"},
    {"correction_status": "later_corrected"}, {"correction_status": "unknown"},
    {"feedback_ref": "event:other"}, {"read": {"offset": 1}}, {"source_layer": "L2"},
])
def test_proposal_requires_one_intact_owner_original(invalid):
    with pytest.raises(UnverifiedInput):
        propose([read(original(**invalid))], "Z-19")


def test_one_detail_never_donates_evidence_to_another_field_revision_or_record():
    row = original()
    other = original("My reference for East Pier is X-3.", ref="other")
    a = read(other, row)
    basis = propose([a], "Z-19")
    assert basis.parameter == "label"
    fact = basis.literal
    assert fact.subject == "West Pier" and fact.attribute == "reference"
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
        propose([a, read(original("My reference for West Pier is OTHER.", ref="b"))], "Z-19")
    row["updated_at"] = 79
    with pytest.raises(UnverifiedInput):
        propose([a], "Z-19")
    with pytest.raises(UnverifiedInput):
        propose([a], "NEW", question=QUESTION + "\nUse NEW instead.", revision=1)
    assert propose([a], "NEW", follow_ups=("Use NEW instead.",)) is None
    assert propose([a], "sample", question="Make a preview.") is None


@pytest.mark.parametrize("question,row,value", [
    ("请核实我的工号后再制作名片。", "我的工号为 1079。", "1079"),
    ("Verify my ID and print a badge.", "My ID is B123.", "B123"),
    ("What is my month for West Pier? Check my records and make a preview.", "My month for West Pier is May.", "May"),
])
def test_explicit_verification_requires_the_released_field_before_any_proposal(question, row, value):
    with pytest.raises(UnverifiedInput):
        propose([], value, question=question)
    assert propose([read(original(row))], value, question=question).literal.value == value


def test_same_question_switching_only_the_source_changes_the_accepted_value():
    question = "上次我给周末市集选的入口是什么？核对记录后用原值制作示例。"
    for correct, other in (("南门", "北门"), ("北门", "南门")):
        evidence = read(original(f"我给周末市集选的入口是{correct}。"), original(f"我给年末市集选的入口是{other}。", ref="b"))
        assert propose([evidence], correct, question=question).literal.value == correct
        with pytest.raises(UnverifiedInput):
            propose([evidence], other, question=question)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", [
    "exact", "wrong", "guess", "corrected", "conflict", "same_batch", "denied", "during_approval", "during_validation",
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
            return ToolResult(success=True, data=read(*findings).result)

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
        calls = [ToolCall(id="dispatch", name="send_message", arguments=dict(body))]
        if case == "same_batch":
            calls.insert(0, ToolCall(id="read", name="memory_query", arguments={"query": QUESTION}))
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
        initial_read=None if case == "same_batch" else InitialRead(QUESTION), before_dispatch=recheck, max_iterations=4,
    )
    assert sent == ([body] if case in {"exact", "follow_up", "revised_target"} else [])
    if case == "follow_up":
        assert len(prompts) == 1 and prompts[0].arguments == body
        return
    if case in {
        "wrong", "guess", "corrected", "conflict", "same_batch", "example", "quoted_follow_up",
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


@pytest.mark.parametrize(("text", "value"), [
    ("What is my reference for East Pier? Verify it before sending.", "X-3"),
    ("Use X-3 instead.", "X-3"),
    ("不对，就查另一个。", None),
    ("Don't send it.", None),
    ("No, East Pier.", None),
])
def test_latest_owner_input_supersedes_a_matching_old_property(text, value):
    page = read(original(), original("My reference for East Pier is X-3.", ref="east"), revision=1)
    for candidate in ("Z-19", "X-3"):
        if candidate == value:
            propose([page], candidate, follow_ups=(text,))
        else:
            with pytest.raises(UnverifiedInput):
                propose([page], candidate, follow_ups=(text,))


def test_target_change_requires_a_new_observation_of_the_latest_property():
    row = original("My reference for East Pier is X-3.", ref="east")
    follow_ups = ("Use NEW instead.", "What is my reference for East Pier? Verify it before sending.")
    with pytest.raises(UnverifiedInput):
        propose([read(row, revision=1)], "X-3", follow_ups=follow_ups)
    with pytest.raises(UnverifiedInput):
        propose([read(row, revision=2)], "NEW", follow_ups=follow_ups)
    supported = propose([read(row, revision=2)], "X-3", follow_ups=follow_ups)
    assert supported.literal.subject == "East Pier"


def test_multiple_property_questions_do_not_authorize_reusing_the_first_answer():
    query = "What is my reference for West Pier? What is my reference for East Pier? Verify my records and send it."
    with pytest.raises(UnverifiedInput):
        propose([read(original())], "Z-19", question=query)


@pytest.mark.parametrize("report", [
    "He said:\nMy reference for West Pier is Z-19.",
    "Example:\nMy reference for West Pier is Z-19.",
    "My reference for West Pier is Z-19. I think.",
    "My reference for West Pier is Z-19. Don't use it.",
    "My reference for West Pier is Z-19. That one is outdated.",
    "My reference for West Pier is Z-19. I don't know if that's correct.",
])
def test_a_matching_fragment_cannot_establish_an_assignment_on_its_own(report):
    with pytest.raises(UnverifiedInput):
        propose([read(original(report))], "Z-19")


@pytest.mark.parametrize("note", [
    "Discard Z-19.", "My reference for West Pier changed.", "Z-19 is outdated.",
    "Don't use Z-19.", "I was wrong about Z-19.", "Z-19 is not current.",
])
def test_separate_owner_reservation_about_the_property_or_value_blocks_reuse(note):
    with pytest.raises(UnverifiedInput):
        propose([read(original(), original(note, ref="follow_up"))], "Z-19")


def test_preceding_value_in_a_later_correction_is_not_a_current_self_report():
    current = original("我的工号是 1079。")
    note = original("我改了工号，1079 不能再用。", ref="follow_up")
    with pytest.raises(UnverifiedInput):
        propose([read(current, note)], "1079", question="请核实我的工号后再制作名片。")


@pytest.mark.parametrize("note", [
    "My reference for East Pier is Z-19.", "My month for West Pier is May.",
    "Discard Z-197.", "East Pier: the other reference may have changed.",
])
def test_unrelated_neighbors_do_not_withdraw_an_unambiguous_assignment(note):
    page = read(original(), original(note, ref="neighbor"))
    assert propose([page], "Z-19").literal.memory_ref == "ticket"


@pytest.mark.parametrize("limit", [
    "conditional_fact_support", "unconfirmed_fact_subject", "unconfirmed_fact_attribute", "conflicting_fact_values",
])
def test_explicit_limits_on_the_original_disallow_its_use_as_proof(limit):
    page = read(original())
    page.result["recall"]["fact_limit"] = limit
    with pytest.raises(UnverifiedInput):
        propose([page], "Z-19")


@pytest.mark.parametrize("value", ["unknown", "unconfirmed", "未知", "不知道", "待定", "never"])
def test_unknown_values_are_not_assignments(value):
    with pytest.raises(UnverifiedInput):
        propose([read(original(f"My reference for West Pier is {value}."))], value)


@pytest.mark.parametrize("tool,arguments", [
    ("get-capabilities", {}), ("find-relevant-tools", {"query": "save"}),
    ("file_read", {"path": "reference.txt"}),
])
def test_evidence_checks_do_not_intercept_discovery_or_the_named_write_prerequisite(tool, arguments):
    question = "Verify my reference for West Pier and save it to reference.txt."
    assert verify_proposal(
        tool, arguments, effect=ToolEffectClass.READ_ONLY, instructions=RunInstructions(question),
        evidence=(read(original()),),
    ) is None


def test_independent_literal_from_owner_does_not_borrow_an_unrelated_read():
    arguments = {"recipient": "Kai", "text": "hello"}
    query = "What is my reference for West Pier? Send Kai a message saying “hello”."
    assert verify_proposal(
        "send_message", arguments, effect=ToolEffectClass.EXTERNAL_WRITE,
        instructions=RunInstructions(query), evidence=(read(original()),),
    ) is None
    for text in (query, "Verify my reference for West Pier and send Kai a message saying “hello”."):
        with pytest.raises(UnverifiedInput):
            verify_proposal(
                "send_message", arguments if text != query else {**arguments, "recipient": "Lee"},
                effect=ToolEffectClass.EXTERNAL_WRITE, instructions=RunInstructions(text), evidence=(read(original()),),
            )


def _task(title, **fields):
    return {
        "action": "create", "request_id": "create-1", "expected_version": 0,
        "fields": {"title": title, "remind_at": "2026-12-31T10:05:00+08:00", "timezone": "Asia/Shanghai", **fields},
    }


def _schedule(prompt, title="喝水", **target):
    return {
        "action": "add",
        "schedule": {
            "title": title,
            "trigger": {"trigger_type": "once", "config": {"run_at": "2026-12-31T10:05:00+08:00"}},
            "target": {"prompt": prompt, **target},
        },
    }


@pytest.mark.parametrize(("tool", "arguments"), [
    ("personal_task_update", _task("该喝水啦")),
    ("schedule", _schedule("提醒用户：该喝水啦。")),
])
def test_a_failed_or_empty_lookup_supplies_no_value_to_an_independent_reminder(tool, arguments):
    for row in [
        ToolExecutionEvidence("memory_query", False, "read_only", "read_only"),
        ToolExecutionEvidence(
            "memory_query", True, "read_only", "read_only", result={"recall": {"status": "not_found", "findings": []}},
        ),
    ]:
        assert verify_proposal(
            tool, arguments, effect=ToolEffectClass.EXTERNAL_WRITE,
            instructions=RunInstructions("过5分钟提醒我喝水"), evidence=(row,),
        ) is None


def test_a_supplied_personal_title_does_not_borrow_an_unrelated_record():
    instructions = RunInstructions("上次聚会在哪里？").append("过5分钟提醒我“喝水”")
    assert verify_proposal(
        "personal_task_update", _task("喝水"), effect=ToolEffectClass.EXTERNAL_WRITE,
        instructions=instructions, evidence=(read(original()),),
    ) is None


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


@pytest.mark.parametrize(("tool", "arguments", "question"), [
    ("file_write", {"path": "label.txt", "content": "Z-19"}, "What is my reference for West Pier? Save it to label.txt."),
    ("schedule", _schedule("提醒我喝水"), "核实我的编号后再提醒我喝水。"),
    ("send_message", {"recipient": "Kai", "text": "Z-19"}, "What is my reference for West Pier? Send it to Kai."),
])
def test_a_failed_read_cannot_supply_a_requested_original(tool, arguments, question):
    with pytest.raises(UnverifiedInput):
        verify_proposal(
            tool, arguments, effect=ToolEffectClass.LOCAL_WRITE if tool == "file_write" else ToolEffectClass.EXTERNAL_WRITE,
            instructions=RunInstructions(question),
            evidence=(ToolExecutionEvidence("memory_query", False, "read_only", "read_only"),),
        )


@pytest.mark.parametrize(("tool", "arguments"), [
    ("personal_task_query", {"search": "回复小王"}),
    ("current_time", {}),
    ("personal_task_update", _task("更新文档")),
    ("schedule", _schedule("提醒用户：现在去更新之前的文档。", title="更新文档")),
])
@pytest.mark.parametrize("instruction", [
    "新建待办：把上次的文件带到会议室",
    "创建任务：核实我的编号再回复小王",
    "Create a task to use my previous outline in a meeting.",
    "Create a task to confirm my reservation and email the hotel.",
    "5分钟后提醒我更新之前的文档",
    "5分钟后提醒我把上次的报告带上",
    "5分钟后提醒我按上次的方案开会",
    "Remind me in five minutes to use my previous outline.",
    "Remind me to use my previous outline in 5 minutes.",
])
def test_incidental_history_words_do_not_imply_a_request_to_copy_a_record(tool, arguments, instruction):
    effect = ToolEffectClass.READ_ONLY if tool in {"personal_task_query", "current_time"} else ToolEffectClass.EXTERNAL_WRITE
    assert verify_proposal(
        tool, arguments, effect=effect,
        instructions=RunInstructions(instruction), evidence=(),
    ) is None


@pytest.mark.parametrize("instruction", [
    "新建待办：核实我的编号再回复小王。核实我的证件号后发给小李。",
    "提醒我去喝水，然后核实我的编号再发给小李。",
    "Create a task to check my number. Verify my ticket before sending it to Kai.",
])
def test_verification_on_an_independent_command_survives_a_task_body(instruction):
    with pytest.raises(UnverifiedInput):
        verify_proposal(
            "send_message", {"recipient": "Kai" if instruction.isascii() else "小李", "text": "Z-19"},
            effect=ToolEffectClass.EXTERNAL_WRITE, instructions=RunInstructions(instruction), evidence=(),
        )


@pytest.mark.parametrize("instruction", [
    "用我上次的编号新建提醒",
    "新建待办，标题用我上次的编号",
    "新建待办：标题用我上次的编号",
    "Create a task: title using my previous reference.",
    "Create a task using my previous reference.",
    "5分钟后提醒我喝水，标题用我上次的编号。",
    "Create a reminder using my previous reference.",
])
@pytest.mark.parametrize(("tool", "arguments"), [
    ("personal_task_update", _task("Z-19")),
    ("schedule", _schedule("提醒我 Z-19")),
])
def test_a_requested_stored_value_needs_support_even_without_a_release(tool, arguments, instruction):
    empty = ToolExecutionEvidence(
        "memory_query", True, "read_only", "read_only", result={"recall": {"status": "not_found", "findings": []}},
    )
    for evidence in ((), (empty,)):
        with pytest.raises(UnverifiedInput):
            verify_proposal(
                tool, arguments, effect=ToolEffectClass.EXTERNAL_WRITE,
                instructions=RunInstructions(instruction), evidence=evidence,
            )


@pytest.mark.parametrize(("tool", "arguments"), [
    ("personal_task_update", _task("喝水")),
    ("schedule", _schedule("提醒我喝水")),
])
@pytest.mark.parametrize("instruction", [
    "核实我的编号后，5分钟后提醒我喝水。",
    "查一下记录，把原值写进标题，5分钟后提醒我喝水。",
])
def test_an_independent_reminder_cannot_bypass_an_explicit_record_dependency(tool, arguments, instruction):
    with pytest.raises(UnverifiedInput):
        verify_proposal(
            tool, arguments, effect=ToolEffectClass.EXTERNAL_WRITE,
            instructions=RunInstructions(instruction), evidence=(read(original()),),
        )


@pytest.mark.parametrize(("tool", "arguments"), [
    ("personal_task_update", _task("Z-19")),
    ("personal_task_update", _task("喝水", body_md="Z-19")),
    ("personal_task_update", {**_task("喝水"), "note": "Z-19"}),
    ("personal_task_update", _task("喝水", references=[{"kind": "memory", "id": "ticket"}])),
    ("personal_task_update", {**_task("喝水"), "action": "update", "item_id": "old", "expected_version": 1}),
    ("schedule", _schedule("提醒我喝水", title="Z-19")),
    ("schedule", _schedule("提醒我喝水，并告诉我 Z-19")),
    ("schedule", _schedule("提醒我喝水", delivery={"audience": "others"})),
    ("schedule", _schedule("提醒我喝水", selected_tools=["web-fetch"])),
    ("schedule", {"action": "remove", "schedule_id": "old"}),
    ("send_message", {"recipient": "Kai", "text": "Z-19"}),
    ("mcp__send_message", {"recipient": "Kai", "text": "Z-19"}),
])
def test_other_payloads_cannot_borrow_authority_from_a_reminder(tool, arguments):
    for instructions in (RunInstructions("5分钟后提醒我“喝水”"), RunInstructions("Z-19").append("5分钟后提醒我“喝水”")):
        with pytest.raises(UnverifiedInput):
            verify_proposal(
                tool, arguments, effect=ToolEffectClass.EXTERNAL_WRITE,
                instructions=instructions, evidence=(read(original()),),
            )


def test_auxiliary_string_argument_cannot_stand_in_for_a_structured_proposal():
    with pytest.raises(UnverifiedInput):
        verify_proposal(
            "prepare_preview", {"note": "Z-19", "details": {"value": "X-3"}}, effect=ToolEffectClass.READ_ONLY,
            instructions=RunInstructions(QUESTION), evidence=(read(original()),),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(("question", "body", "accepted", "verified"), [
    ("Verify my reference for West Pier and save it to reference.txt.", "Z-19", True, True),
    ("Read my records for the reference for West Pier and save it to reference.txt.", "Z-19", True, True),
    ("Read my records for the reference for West Pier and save it to reference.txt.", "X-3", False, False),
    ("What is my reference for West Pier? Save it to reference.txt.", "Z-19", True, True),
    ("What is my reference for West Pier? Save it to reference.txt.", "X-3", False, False),
    ("查一下记录，把我之前的原值保存到 reference.txt。", "X-3", False, False),
    ("查我的记录，整理成表格，保存到 reference.txt。", "| Place |\n|---|\n| West Pier |", True, False),
    ("Check my notes for both piers and save a table to reference.txt.", "West | East", True, False),
    ("查一下记录，把两个码头整理成表格保存到 reference.txt。", "West | East", True, False),
])
@pytest.mark.parametrize("existing", [False, True])
async def test_memory_reuse_is_checked_on_a_real_workspace_write(
    question, body, accepted, verified, existing, tmp_path, runtime_paths_with_schema,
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
            return ToolResult(success=True, data=read(other, original()).result)

    approvals = []

    class Decisions(AllowAllPermissionGateway):
        async def gate(self, **kwargs):
            if kwargs["tool_name"] == "file_write":
                approvals.append(kwargs.get("memory_basis"))
            return await super().gate(**kwargs)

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
    steps.append(ToolCall("write", "file_write", {"path": target.name, "content": body}))
    calls = iter(steps)

    async def reply(**kwargs):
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
    assert bool(approvals and approvals[0]) == verified
    if accepted:
        assert result.succeeded
    else:
        assert result.failure_reason == "lookup_unverified_input"


@pytest.mark.parametrize("question", [
    "不要查我的记录。仅在有唯一依据时把上次的编号发给小王。",
    "Don't open my records. Send my original value to Kai only if verified.",
])
def test_an_opt_out_cannot_prove_a_condition_for_dispatch(question):
    with pytest.raises(UnverifiedInput):
        verify_proposal(
            "send_message", {"text": "X-3"}, effect=ToolEffectClass.EXTERNAL_WRITE,
            instructions=RunInstructions(question), evidence=(),
        )


@pytest.mark.parametrize("change", [
    {"attachments": ["extra"]}, {"text": "different"}, {"body": "other"},
])
def test_independent_copy_excludes_unrequested_content(change):
    with pytest.raises(UnverifiedInput):
        verify_proposal(
            "send_message", {"recipient": "Kai", "text": "hello", **change}, effect=ToolEffectClass.EXTERNAL_WRITE,
            instructions=RunInstructions("What is my reference for West Pier? Send Kai a message saying “hello”."),
            evidence=(read(original()),),
        )


def _copy_value(request, records, value):
    return verify_proposal(
        "file_write", {"path": "label.txt", "content": value}, effect=ToolEffectClass.LOCAL_WRITE,
        instructions=RunInstructions(request), evidence=(read(*records),),
    )


@pytest.mark.parametrize(("request_text", "statement", "neighbor", "expected", "incorrect"), [
    ("Read my records for the reference for West Pier and save it to label.txt.",
     "My reference for West Pier is Z-19.", "My reference for East Pier is X-3.", "Z-19", "X-3"),
    ("Check my notes for my reference for East Pier then write it to label.txt.",
     "My reference for East Pier is X-3.", "My reference for West Pier is Z-19.", "X-3", "Z-19"),
    ("请从记录中核实我给周末市集选的入口后，把原值保存到 label.txt。",
     "我给周末市集选的入口是南门。", "我给年末市集选的入口是北门。", "南门", "北门"),
    ("查一下我的记录，核对我给周末市集选的入口后，把原值保存到 label.txt。",
     "我给周末市集选的入口是南门。", "我给年末市集选的入口是北门。", "南门", "北门"),
])
def test_a_record_command_must_bind_the_same_property_as_a_question(
    request_text, statement, neighbor, expected, incorrect,
):
    rows = [original(neighbor, ref="other"), original(statement)]
    basis = _copy_value(request_text, rows, expected)
    assert basis.literal.memory_ref == "ticket"
    with pytest.raises(UnverifiedInput):
        _copy_value(request_text, rows, incorrect)
    with pytest.raises(UnverifiedInput):
        _copy_value(request_text, [*rows, original(statement.replace(expected, incorrect), ref="rival")], expected)


@pytest.mark.parametrize("instruction", [
    "Read my records for the reference and save it to label.txt.",
    "Read my records for the reference for East Pier and save it to label.txt.",
    "Read my records for the reference for West Pier and East Pier and save it to label.txt.",
    "Verify my reference for West Pier and my other reference and save it to label.txt.",
    "Check my records for the reference for West Pier last year and save it to label.txt.",
    "查一下记录，把我之前的原值保存到 label.txt。",
])
def test_copy_cannot_omit_or_switch_a_property(instruction):
    with pytest.raises(UnverifiedInput):
        _copy_value(instruction, [original()], "Z-19")


def test_equal_literals_cannot_mask_an_ambiguous_property():
    records = [original("北港的站台名是西站。"), original("北港站台的名是西站。", ref="other")]
    with pytest.raises(UnverifiedInput):
        _copy_value("北港站台名是什么？把原值保存到 label.txt。", records, "西站")
