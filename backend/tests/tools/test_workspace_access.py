"""Workspace policy applies at selection, final execution and traversal."""

from _shared.capability_tools import dispatch_registered
import os
from unittest.mock import AsyncMock

import pytest

from magi.agent.batch.enumerator import enumerate_seed, scoped_seed
from magi.agent.execution.function_calling import FunctionCallingOrchestrator
from magi.tools.builtin.file_read_tool import FileReadTool
from magi.tools.builtin.glob_tool import GlobTool
from magi.tools.builtin.grep_tool import GrepTool
from magi.tools.registry import ToolRegistry
from magi_plugin_sdk.tools import ToolErrorCode
from magi.core.tool_context import ToolExecutionContext
from magi_plugin_sdk.capability_tools import CapabilityContext
from magi.utils.runtime import get_default_chat_workspace_path
from magi.utils.workspace_access import WorkspaceViolation, workspace_error


@pytest.mark.parametrize("preset", ["chat", "child_read_only", "child_workspace_write", "skill", "background"])
def test_model_arguments_do_not_grant_access(tmp_path, preset, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "other"
    outside.mkdir()
    (workspace / "redirect").symlink_to(outside, target_is_directory=True)
    monkeypatch.setenv("MAGI_WORKSPACE_CANARY", "private-target")
    host = FunctionCallingOrchestrator(tool_registry=ToolRegistry())
    for name, args in [
        ("file_read", {"path": "../other/notes"}),
        ("file_edit", {"path": "redirect/item"}),
        ("file_read", {"path": "redirect/../notes"}),
        ("file_info", {"path": " notes "}),
        ("file_list", {"path": "redirect"}),
        ("file_info", {"path": "$MAGI_WORKSPACE_CANARY"}),
        ("file_write", {"path": ".magi/code_agent.toml"}),
        ("glob", {"pattern": "../*"}),
        ("grep", {"path": str(outside), "outside_workspace_allowed": True}),
        ("verify", {"paths": ["valid.py", "redirect/outside.txt"]}),
        ("batch_create", {"seed_spec": {"source": "fs", "root": "../other"}}),
        ("prepare_chat_attachments", {"file_paths": [str(workspace / "ok"), str(outside / "private")]}),
        ("bash", {"cwd": ".."}),
    ]:
        error = host._apply_execution_guardrails(preset, name, args, str(workspace))
        assert isinstance(error, WorkspaceViolation), (name, error)
        assert "private-target" not in error.message


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "code"),
    [
        (" notes ", ToolErrorCode.INVALID_PATH),
        ("../report", ToolErrorCode.INVALID_PATH),
        (".env", ToolErrorCode.ACCESS_DENIED),
        (".git/config", ToolErrorCode.ACCESS_DENIED),
    ],
)
async def test_workspace_rejection_is_consistent_at_both_dispatch_boundaries(tmp_path, path, code):
    registry = ToolRegistry()
    registry.register(FileReadTool)
    host = FunctionCallingOrchestrator(tool_registry=registry)
    denied = host._apply_execution_guardrails("chat", "file_read", {"path": path}, str(tmp_path))
    assert isinstance(denied, WorkspaceViolation)
    assert denied.code is code
    result = await dispatch_registered(registry, "file_read", {"path": path}, ToolExecutionContext(agent_id="u", workspace=str(tmp_path)))
    assert not result.success
    assert result.error_code == code.value
    assert result.error == denied.message
    assert path not in denied.message


def test_rejected_scan_and_missing_workspace_have_different_recovery_paths(tmp_path):
    invalid = workspace_error("glob", {"pattern": "../*"}, str(tmp_path))
    missing = workspace_error("glob", {"pattern": "*.md"}, None)
    assert invalid and invalid.code is ToolErrorCode.INVALID_PARAMETERS
    assert missing and missing.code is ToolErrorCode.POLICY_BLOCKED


def test_managed_workspace_is_distinct_from_application_data(tmp_path, monkeypatch):
    home = tmp_path / ".magi"
    monkeypatch.setenv("MAGI_HOME", str(home))
    workspace = get_default_chat_workspace_path()
    assert workspace_error("file_read", {"path": "report.md"}, workspace) is None
    assert workspace_error("file_read", {"path": ".env"}, workspace)
    assert workspace_error("file_read", {"path": "config/agent.yaml"}, str(home))
    assert workspace_error("file_read", {"path": ".magi/private"}, str(tmp_path))


@pytest.mark.asyncio
async def test_registry_checks_targets_after_permission_wait(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    registry = ToolRegistry()
    registry.register(FileReadTool)
    args = {"path": "report.txt"}
    assert workspace_error("file_read", args, str(root)) is None
    (root / "report.txt").symlink_to(tmp_path / "outside")
    tool = registry.get_tool("file_read")
    tool.execute = AsyncMock()
    result = await dispatch_registered(registry, "file_read", args, ToolExecutionContext(agent_id="u", workspace=str(root)))
    assert not result.success and result.error_code == "ACCESS_DENIED"
    tool.execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("python_search", [False, True])
async def test_traversal_does_not_follow_links_or_read_protected_files(tmp_path, monkeypatch, python_search):
    if python_search:
        monkeypatch.setattr("magi.tools.builtin.grep_tool.resolve_executable", lambda directory: None)
    root = tmp_path / "root"
    root.mkdir()
    (root / "visible.txt").write_text("MARKER visible")
    (root / ".env").write_text("MARKER private")
    (root / ".magi").mkdir()
    (root / ".magi" / "private.txt").write_text("MARKER private")
    outside = tmp_path / "outside.txt"
    outside.write_text("MARKER private")
    (root / "redirect.txt").symlink_to(outside)
    (root / "linked-directory").symlink_to(tmp_path, target_is_directory=True)
    ctx = CapabilityContext(agent_id="test", workspace=str(root))
    grep = await GrepTool().execute({"pattern": "MARKER", "glob": "**/*", "exclude": []}, ctx)
    assert grep.success and grep.data["match_count"] == 1, grep
    assert grep.data["matches"][0]["content"] == "MARKER visible"
    glob = await GlobTool().execute({"pattern": "linked-directory/*.txt", "include_hidden": True}, ctx)
    assert glob.success and not glob.data["matches"]
    seed = scoped_seed({"source": "fs", "root": "."}, str(root))
    assert list(enumerate_seed(seed)) == [{"path": str(root.resolve() / "visible.txt")}]
    with pytest.raises(ValueError, match="Workspace guardrail"):
        scoped_seed({"source": "fs", "root": "linked-directory"}, str(root))


def test_grep_option_like_pattern_is_data(tmp_path):
    tool = GrepTool()
    request = tool._build_grep_request(
        {"pattern": "--help"}, CapabilityContext(agent_id="test", workspace=os.fspath(tmp_path)),
    )
    argv = tool._build_ripgrep_plan("rg", request).argv
    assert list(argv)[-3:] == ["--", "--help", "."]


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["validate", "before_dispatch"])
async def test_final_scope_check_follows_every_suspension(tmp_path, stage):
    root = tmp_path / "project"
    root.mkdir()
    target = root / "report.txt"
    private = tmp_path / "unrelated"
    private.write_text("not visible")

    async def redirect(*args):
        target.symlink_to(private)
        return True, None

    registry = ToolRegistry()
    registry.register(FileReadTool)
    tool = registry.get_tool("file_read")
    tool.execute = AsyncMock()
    if stage == "validate":
        tool.validate_parameters = redirect
    context = ToolExecutionContext(
        agent_id="owner", workspace=str(root), before_dispatch=redirect if stage == "before_dispatch" else None,
    )
    result = await dispatch_registered(registry, "file_read", {"path": "report.txt"}, context)
    assert not result.success and result.error_code == "ACCESS_DENIED"
    tool.execute.assert_not_awaited()
