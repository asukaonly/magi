"""Tests for unified parent and child run guardrails."""
from __future__ import annotations

from agent.agent_run_helpers import StubToolNames
import os
from typing import Any, AsyncIterator, Dict, List, Optional

import pytest

from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.function_calling import FunctionCallingOrchestrator, ToolCall
from magi.llm.base import LLMAdapter
from magi.llm.model_context import ModelContextProfile, ResolvedModel
from magi.skills.schema import SkillResult
from magi_plugin_sdk.tools import ToolErrorCode, ToolResult
from magi.utils.workspace_access import WorkspaceViolation


class _DummyLLMAdapter(LLMAdapter):
    def __init__(self) -> None:
        self._model = "dummy-model"

    async def generate(
        self,
        prompt: str,
        max_tokens: Optional[int] = None,
        temperature: float = 0.7,
        **kwargs,
    ) -> str:
        _ = (prompt, max_tokens, temperature, kwargs)
        return ""

    async def generate_stream(
        self,
        prompt: str,
        max_tokens: Optional[int] = None,
        temperature: float = 0.7,
        **kwargs,
    ) -> AsyncIterator[str]:
        _ = (prompt, max_tokens, temperature, kwargs)
        if False:
            yield ""

    async def chat(
        self,
        messages: List[Dict[str, str]],
        max_tokens: Optional[int] = None,
        temperature: float = 0.7,
        **kwargs,
    ) -> str:
        _ = (messages, max_tokens, temperature, kwargs)
        return ""

    async def chat_stream(
        self,
        messages: List[Dict[str, str]],
        max_tokens: Optional[int] = None,
        temperature: float = 0.7,
        **kwargs,
    ) -> AsyncIterator[str]:
        _ = (messages, max_tokens, temperature, kwargs)
        if False:
            yield ""

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def provider_name(self) -> str:
        return "openai"


class _DummyToolRegistry(StubToolNames):
    def get_tool(self, name):
        from types import SimpleNamespace

        return SimpleNamespace(get_schema=lambda: SimpleNamespace(
            name=name, effect_class="read_only", effect_replay_policy="read_only",
        ))

    def is_skill(self, name: str) -> bool:
        _ = name
        return False

    def get_tool_info(self, _name: str) -> dict[str, Any]:
        return {"dangerous": False}

    async def execute(self, dispatch, arguments: dict[str, Any], _context) -> ToolResult:
        return ToolResult(success=True, data={"tool_name": dispatch.name, "arguments": arguments})


class _RecordingLLMPool:
    def __init__(self, adapter: LLMAdapter) -> None:
        self._adapter = adapter
        self.requested = 0

    def resolve(self) -> ResolvedModel:
        self.requested += 1
        return ResolvedModel(
            adapter=self._adapter,
            context=ModelContextProfile(
                provider_id="openai",
                model_id="dummy-model",
                context_window=200_000,
                max_output_tokens=8_000,
            ),
        )


def _executor() -> FunctionCallingOrchestrator:
    return FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=_DummyToolRegistry(),  # type: ignore[arg-type]
    )


class _RecordingSkillRunner:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def execute(
        self,
        skill_name: str,
        arguments: Optional[list[str]] = None,
        context: Optional[dict[str, Any]] = None,
    ) -> SkillResult:
        self.calls.append(
            {
                "skill_name": skill_name,
                "arguments": list(arguments or []),
                "context": dict(context or {}),
            }
        )
        return SkillResult(success=True, content="ok", metadata={})


async def test_function_calling_orchestrator_uses_injected_active_model() -> None:
    pool = _RecordingLLMPool(_DummyLLMAdapter())
    executor = FunctionCallingOrchestrator(
        active_model_provider=pool.resolve,
        tool_registry=_DummyToolRegistry(),  # type: ignore[arg-type]
    )

    result = await executor._call_llm_without_tools(
        system_prompt="You are helpful.",
        messages=[{"role": "user", "content": "hi"}],
    )

    assert result["content"] == ""
    assert pool.requested == 1
    assert executor._context_compactor.effective_window == 200_000


@pytest.mark.parametrize(
    "arguments,pattern",
    [
        ({"pattern": "*", "path": "~/code/magi"}, "*"),
        ({"pattern": "frontend/*.tsx"}, "frontend/*.tsx"),
        ({"pattern": "**/*", "recursive": True}, "*"),
    ],
)
def test_child_glob_rules_bound_default_and_recursive_scans(arguments, pattern):
    guarded = _executor()._apply_execution_guardrails(
        execution_preset="child_read_only", tool_name="glob", arguments=arguments,
        execution_workspace="~/code/magi",
    )
    assert guarded["pattern"] == pattern
    assert guarded["recursive"] is False
    assert guarded["max_results"] == 200
    assert "node_modules" in guarded["exclude"]


def test_child_guardrail_clamps_max_results_for_grep() -> None:
    executor = _executor()
    guarded_args = executor._apply_execution_guardrails(
        execution_preset="child_read_only",
        tool_name="grep",
        arguments={"pattern": "TODO", "glob": "backend/**/*.py", "max_results": 5000},
    )

    assert guarded_args["max_results"] == 200
    assert guarded_args["recursive"] is True
    assert "dist" in guarded_args["exclude"]


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name", ["glob", "grep"])
@pytest.mark.parametrize("pattern", ["package-lock.json", "**/package-lock.json"])
@pytest.mark.parametrize("exclusions", [None, [], ["unrelated.json"]])
async def test_child_scans_keep_explicit_lockfile_targets(
    tmp_path, tool_name, pattern, exclusions
) -> None:
    from magi.tools.builtin.glob_tool import GlobTool
    from magi.tools.builtin.grep_tool import GrepTool
    from magi_plugin_sdk.capability_tools import CapabilityContext

    target = tmp_path / "package-lock.json"
    target.write_text('{"dependency": "1.0"}\n', encoding="utf-8")
    arguments = {"path": str(tmp_path), "pattern": pattern}
    if tool_name == "grep":
        arguments.update(pattern="dependency", glob=pattern)
    if exclusions is not None:
        arguments["exclude"] = exclusions
    guarded = _executor()._apply_execution_guardrails(
        "child_read_only", tool_name, arguments, str(tmp_path)
    )
    tool = GlobTool() if tool_name == "glob" else GrepTool()
    result = await tool.execute(
        guarded, CapabilityContext(agent_id="child", workspace=str(tmp_path))
    )
    assert result.success, result.error
    assert len(result.data["matches"]) == 1


def test_child_scan_defaults_and_explicit_exclusions_remain_distinct() -> None:
    executor = _executor()
    for extra, expected in [(None, True), ([], False), (["package-lock.json"], True)]:
        arguments = {"pattern": "**/*.json"}
        if extra is not None:
            arguments["exclude"] = extra
        guarded = executor._apply_execution_guardrails(
            "child_read_only", "glob", arguments
        )
        assert ("package-lock.json" in guarded["exclude"]) is expected
        assert guarded["max_results"] == 200


def test_workspace_write_child_guardrail_rewrites_root_recursive_glob() -> None:
    executor = _executor()
    guarded_args = executor._apply_execution_guardrails(
        execution_preset="child_workspace_write",
        tool_name="glob",
        execution_workspace="/tmp/repo",
        arguments={"pattern": "**/*", "path": "/tmp/repo", "recursive": True, "max_results": 5000},
    )

    assert guarded_args["pattern"] == "*"
    assert guarded_args["recursive"] is False
    assert guarded_args["max_results"] == 200
    assert "node_modules" in guarded_args["exclude"]


def test_workspace_write_child_guardrail_blocks_root_wide_grep() -> None:
    executor = _executor()
    guarded_args = executor._apply_execution_guardrails(
        execution_preset="child_workspace_write",
        tool_name="grep",
        arguments={"pattern": "TODO", "glob": "**/*", "path": "~/repo"},
        execution_workspace=os.path.expanduser("~/repo"),
    )

    assert isinstance(guarded_args, WorkspaceViolation)
    assert guarded_args.code is ToolErrorCode.INVALID_PARAMETERS
    assert "root-wide grep" in guarded_args.message


def test_workspace_root_path_uses_managed_workspace_when_missing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    from magi.agent.execution.function_calling import guardrails as function_calling_module

    fallback_cwd = tmp_path / "cwd"
    managed_workspace = tmp_path / "managed-chat-workspace"
    fallback_cwd.mkdir()
    managed_workspace.mkdir()

    monkeypatch.chdir(fallback_cwd)
    monkeypatch.setattr(
        function_calling_module,
        "get_default_chat_workspace_path",
        lambda: str(managed_workspace),
        raising=False,
    )

    executor = _executor()

    assert executor._is_workspace_root_path(str(managed_workspace), None) is True
    assert executor._is_workspace_root_path(str(fallback_cwd), None) is False


def test_chat_guardrail_blocks_scan_outside_active_workspace(tmp_path) -> None:
    executor = _executor()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    guarded_args = executor._apply_execution_guardrails(
        execution_preset="chat",
        tool_name="glob",
        arguments={"pattern": "**/*.py", "path": str(outside)},
        execution_workspace=str(workspace),
    )

    assert isinstance(guarded_args, WorkspaceViolation)
    assert guarded_args.code is ToolErrorCode.ACCESS_DENIED


def test_chat_guardrail_allows_scan_within_active_workspace(tmp_path) -> None:
    executor = _executor()
    workspace = tmp_path / "workspace"
    nested = workspace / "backend"
    nested.mkdir(parents=True)

    guarded_args = executor._apply_execution_guardrails(
        execution_preset="chat",
        tool_name="grep",
        arguments={"pattern": "todo", "path": str(nested), "glob": "*.py"},
        execution_workspace=str(workspace),
    )

    assert guarded_args == {
        "pattern": "todo",
        "path": str(nested),
        "glob": "*.py",
    }


def test_chat_guardrail_rejects_model_supplied_scope_override(tmp_path) -> None:
    executor = _executor()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    guarded_args = executor._apply_execution_guardrails(
        execution_preset="chat",
        tool_name="glob",
        arguments={
            "pattern": "**/*.py",
            "path": str(outside),
            "outside_workspace_allowed": True,
        },
        execution_workspace=str(workspace),
    )

    assert isinstance(guarded_args, WorkspaceViolation)
    assert guarded_args.code is ToolErrorCode.ACCESS_DENIED


@pytest.mark.asyncio
async def test_execute_tool_call_reports_denied_workspace_escape(tmp_path) -> None:
    from unittest.mock import AsyncMock

    registry = _DummyToolRegistry()
    execute = AsyncMock(wraps=registry.execute)
    registry.execute = execute
    executor = FunctionCallingOrchestrator(llm_adapter=_DummyLLMAdapter(), tool_registry=registry)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    result = await executor._execute_tool_call(
        tool_call=ToolCall(
            id="call-1", name="glob", arguments={"pattern": "**/*.json", "path": str(outside)}
        ),
        instructions=RunInstructions("帮我看看 AnotherProject 是怎么做的"),
        user_id="u",
        session_id="s",
        turn_id="t",
        execution_preset="chat",
        execution_agent_id="a",
        execution_workspace=str(workspace),
        run_id="run-1",
    )

    assert result.success is False
    assert result.error_code == "ACCESS_DENIED"

    execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_execute_skill_passes_execution_workspace_to_skill_runner(tmp_path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    from agent.permission_helpers import AllowAllPermissionGateway
    from magi.skills.schema import SkillMetadata
    from magi.tools.registry import ToolRegistry

    skill_runner = _RecordingSkillRunner()
    registry = ToolRegistry()
    registry.register_skill_index({"demo": SkillMetadata(name="demo", description="Demo", directory=workspace)})
    executor = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=registry,
        skill_runner=skill_runner,
        permission_gateway=AllowAllPermissionGateway(),
    )

    result = await executor._execute_tool_call(
        tool_call=ToolCall(id="demo-call", name="skill_demo", arguments={"path": "src"}),
        instructions=RunInstructions("demo"), user_id="user-1", session_id="actual", turn_id="turn",
        execution_preset="chat", execution_agent_id="agent", run_id="run",
        execution_workspace=str(workspace),
    )

    assert result.success is True
    assert result.dispatched_arguments == {"path": "src"}
    assert len(skill_runner.calls) == 1
    recorded_call = skill_runner.calls[0]
    assert recorded_call["skill_name"] == "demo"
    assert recorded_call["arguments"] == ["src"]
    assert recorded_call["context"]["user_id"] == "user-1"
    assert recorded_call["context"]["session_id"] == "actual"
    assert recorded_call["context"]["workspace"] == str(workspace.resolve())
    assert "env_vars" not in recorded_call["context"]
    assert "HOME" not in recorded_call["context"]
