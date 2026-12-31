"""A document publication already read back by the host needs no second tool call."""

from dataclasses import replace
from hashlib import sha256

import pytest

from magi.agent.execution.action_binding import bind_actions
from magi.agent.execution.completion_gate import CompletionGate
from magi.agent.execution.completion_policy import CompletionPolicy
from magi.agent.execution.evidence import ToolExecutionEvidence, validation_checks
from magi.tools.builtin.file_edit_tool import FileEditTool
from magi.tools.builtin.file_read_tool import FileReadTool
from magi.tools.builtin.file_write_tool import FileWriteTool
from magi.tools.builtin.verify_tool import VerifyTool
from magi_plugin_sdk.capability_tools import CapabilityContext


async def _publish(tmp_path, name, op="create"):
    ctx = CapabilityContext(agent_id="test", workspace=str(tmp_path), caller_session_id="s")
    if op != "create":
        (tmp_path / name).write_text("original content", encoding="utf-8")
        assert (await FileReadTool().execute({"path": name}, ctx)).success
    if op == "edit":
        tool, args = FileEditTool(), dict(path=name, old_string="original", new_string="new")
    else:
        tool, args = FileWriteTool(), dict(path=name, content="note α", mode="append" if op == "append" else "overwrite")
    result = await tool.execute(args, ctx)
    assert result.success and result.data["readback_verified"]
    key = tool.get_schema().name
    receipts = bind_actions(
        key, args, success=True, result=result.data, workspace=ctx.workspace, user_id="test", session_id="s", turn_id="turn",
    )
    assert receipts[0].confirmed
    return ctx, ToolExecutionEvidence(
        key, True, "local_write", "reconcilable", result=result.data, action_receipts=receipts,
    )


def _gate(*evidence):
    return CompletionGate().evaluate(policy=CompletionPolicy(), evidence=list(evidence), repair_iterations=0)


@pytest.mark.parametrize("name,op", [
    ("new.txt", "create"), ("original.md", "overwrite"), ("notes.MARKDOWN", "append"),
    ("notes.rst", "edit"), ("README", "create"), ("License", "create"), ("NOTICE", "edit"),
    ("changelog", "append"),
])
async def test_document_receipt_matches_an_independent_verification(tmp_path, name, op):
    ctx, item = await _publish(tmp_path, name, op)
    assert _gate(item).complete
    check, = validation_checks(item)
    actual = await VerifyTool().execute({"mode": "paths", "paths": [name]}, ctx)
    audit, = actual.data["results"]
    assert check["verifier"] == "text.readback"
    assert check["check_kind"] == "readback"
    assert check["content_sha256"] == sha256((tmp_path / name).read_bytes()).hexdigest()
    assert check == {key: audit[key] for key in check}


@pytest.mark.parametrize("name", [
    "code.py", "code.ts", "page.jsx", "page.js", "settings.json", "settings.toml", "list.csv", "table.tsv",
    "rules.YAML", "rules.yml", "notes.bin", "README.py", "script", "a.md.py",
])
async def test_content_identity_alone_does_not_validate_other_formats(tmp_path, name):
    _, saved = await _publish(tmp_path, name)
    assert not validation_checks(saved)
    assert _gate(saved).reason_code == "validation_required"


async def test_readback_needs_a_bound_current_version_and_cannot_prove_another_effect(tmp_path):
    _, saved = await _publish(tmp_path, "notes.txt")
    assert _gate(saved).complete
    checks = validation_checks(saved)
    forged = {**saved.result, "results": checks}
    receipt, = saved.action_receipts
    for invalid in (
        replace(saved, result=forged, action_receipts=()),
        replace(saved, tool_name="other", result=forged),
        replace(saved, action_receipts=(replace(receipt, confirmed=False),)),
        replace(saved, action_receipts=(replace(receipt, version="a" * 64),)),
        replace(saved, action_receipts=(replace(receipt, target=str(tmp_path / "other.txt")),)),
    ):
        assert _gate(invalid).reason_code == "validation_required"
    assert _gate(replace(saved, error_code="TOOL_EFFECT_UNCERTAIN")).reason_code == "uncertain_effect"
    _, code = await _publish(tmp_path, "a.py")
    assert _gate(code, saved).reason_code == "validation_required"
    changed = ToolExecutionEvidence("bash", True, "local_write", "reconcilable", result={"return_code": 0, "command_succeeded": True, "timed_out": False})
    assert _gate(saved, changed).reason_code == "validation_required"
    failed = ToolExecutionEvidence("verify", True, "read_only", "read_only", result={
        "results": [{**checks[0], "status": "fail", "verifier": "project.check"}],
    })
    assert _gate(saved, failed).reason_code == "validation_failed"
    assert _gate(saved, failed, saved).reason_code == "validation_failed"
    failed_bytes = replace(failed, result={"results": [{**checks[0], "status": "fail"}]})
    assert _gate(saved, failed_bytes).reason_code == "validation_failed"
    assert _gate(saved, failed_bytes, saved).complete
