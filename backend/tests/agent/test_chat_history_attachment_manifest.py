"""Exercise the stored attachment page through prompt assembly and the registered reader."""

import json
import re

import pytest

from _shared.chat_inputs import accept_chat_input
from _shared.chat_stores import build_chat_reader
from _shared.capability_tools import invoke_tool
from magi.agent.execution.action_binding import bind_actions
from magi.agent.execution.evidence import ToolExecutionEvidence
from magi.agent.execution.plan_evidence import PlanEvidence
from magi.agent.execution.function_calling.postprocessor import FunctionCallingPostprocessor
from magi.agent.execution.function_calling.types import ToolCallResult
from magi.bootstrap.tool_capabilities import build_tool_capabilities, reset_tool_capabilities
from magi.chat.storage.sqlite_store import SqliteChatRepository
from magi.chat.task_agent.context_assembler import ChatContextAssembler
from magi.core.chat_read_models import InvalidPageCursor
from magi.tools.builtin.read_chat_attachment_tool import ReadChatAttachmentTool
from magi.core.tool_context import ToolExecutionContext
from magi.utils.runtime import get_runtime_paths, set_runtime_dir


@pytest.fixture
async def session(runtime_paths_with_schema, monkeypatch):
    paths = runtime_paths_with_schema
    store = SqliteChatRepository(db_path=str(paths.chat_db_path), runtime_paths=paths)
    await store.initialize()
    reader = build_chat_reader(runtime_paths=paths)
    monkeypatch.setattr("magi.chat.provider.get_chat_read_service", lambda: reader)
    messages = {}

    async def write(turn, indices):
        items = []
        for i in indices:
            identity, name = f"att-{i}", "report.txt"
            path = paths.chat_files_dir / "sample" / turn / f"{identity}__{name}"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"file {i}", encoding="utf-8")
            items.append(dict(
                attachment_id=identity, kind="file", original_name=name, parse_status="parsed",
                page_count=28, character_count=14355, storage_path=path.relative_to(paths.base_dir).as_posix(),
            ))
        messages[turn] = (await accept_chat_input(store,
            session_id="sample", user_id="owner", turn_id=turn, message_text="File",
            attachment_payloads=items, created_at_ms=1000 + len(messages),
        )).message

    original = get_runtime_paths().base_dir
    set_runtime_dir(paths.base_dir)
    reset_tool_capabilities()
    try:
        yield store, reader, messages, write
    finally:
        reset_tool_capabilities()
        set_runtime_dir(original)
        reader.close()
        await store.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("one_message", [True, False])
async def test_older_files_are_discoverable_via_production_manifest_and_reader(session, one_message):
    store, reader, _, write = session
    if one_message:
        await write("batch", range(42))
    else:
        for index in range(42):
            await write(f"turn-{index}", [index])
    assembler = ChatContextAssembler(chat_store=store, chat_read_service_factory=lambda: reader)
    history = await assembler.get_or_load_history_context("owner", "sample")
    manifest = history.session_summary
    assert "# Session Attachment References" in manifest
    assert "name=report.txt" in manifest and "pages=28" in manifest and "chars=14355" in manifest
    assert "turn_id=" + ("batch" if one_message else "turn-2") in manifest
    assert re.findall(r"- attachment_id=([^;]+);", manifest) == [f"att-{i}" for i in range(2, 42)]
    continuation = re.search(r'read_chat_attachment\(action="list", before="([^"]+)"\)', manifest)[1]
    tool = ReadChatAttachmentTool()
    context = ToolExecutionContext(
        agent_id="chat", env_vars={"user_id": "owner", "session_id": "sample", "turn_id": "current"},
        capabilities=build_tool_capabilities(),
    )
    parameters = {"action": "list", "before": continuation}
    assert (await tool.validate_parameters(parameters))[0]
    page = await invoke_tool(tool, parameters, context)
    assert page.success and page.data["next_before"] is None
    assert [item["attachment_id"] for item in page.data["references"]] == ["att-0", "att-1"]
    assert "storage" not in str(page.data)
    receipts = bind_actions(
        "read_chat_attachment", parameters, success=True, result=page.data,
        user_id="owner", session_id="sample", workspace=None, turn_id="turn",
    )
    call = ToolCallResult("lookup", "read_chat_attachment", True, data=page.data, action_receipts=receipts)
    seen = FunctionCallingPostprocessor().project_tool_result("read_chat_attachment", call, evidence_ref="a")
    assert json.loads(seen.message["content"])["data"]["references"] == page.data["references"]
    assert not seen.receipts
    listing = ToolExecutionEvidence(
        "read_chat_attachment", True, "read_only", "read_only", action_receipts=seen.receipts, result=page.data,
    )
    proof = PlanEvidence.for_dispatch([listing], "")
    assert proof("tool", "read_chat_attachment", (listing.evidence_id,))
    assert not proof("attachment", "att-0", (listing.evidence_id,))
    result = await invoke_tool(tool, {"attachment_id": "att-0"}, context)
    assert result.success and "file 0" in str(result.data)
    for implied in ({"session_id": "other"}, {"attachment_id": "att-0"}, {"before": "invalid"}):
        assert not (await invoke_tool(tool, {**parameters, **implied}, context)).success
    hidden = context.model_copy(update={"allow_memory_lookup": False})
    assert not (await invoke_tool(tool, parameters, hidden)).success


@pytest.mark.asyncio
async def test_page_position_survives_deleted_anchor_and_never_borrows_other_sessions(session):
    store, reader, messages, write = session
    assembler = ChatContextAssembler(chat_store=store, chat_read_service_factory=lambda: reader)
    for index in range(4):
        await write(f"turn-{index}", [index])
    page = await reader.aget_session_attachment_page("owner", "sample", limit=2)
    assert [row["attachment_id"] for row in page.references] == ["att-2", "att-3"]
    assert page.before
    first = await assembler.get_or_load_history_context("owner", "sample")
    assert "att-2;" in first.session_summary
    for user, scope in (("other", "sample"), ("owner", "other")):
        with pytest.raises(InvalidPageCursor):
            await reader.aget_session_attachment_page(user, scope, before=page.before)
    for i in (2, 0):
        assert await reader.aforget_message_artifacts("owner", "sample", messages[f"turn-{i}"].message_id)
    await write("later", [9])
    remaining = await reader.aget_session_attachment_page("owner", "sample", limit=2, before=page.before)
    assert [row["attachment_id"] for row in remaining.references] == ["att-1"]
    assert not remaining.before
    current = await assembler.get_or_load_history_context("owner", "sample")
    assert "att-2;" not in current.session_summary and "att-0;" not in current.session_summary
