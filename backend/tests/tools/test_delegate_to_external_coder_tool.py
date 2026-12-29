"""Integration tests for delegate_to_external_coder builtin tool."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import pytest
from magi.core.tool_capabilities import ToolCapabilities
from magi_plugin_sdk.providers import ExternalAgentEvent, ExternalAgentResult
from magi_plugin_sdk.runtime import PluginConnection

from _shared.provider_tools import provider_tools
from magi.plugins.providers import PluginProviderRegistry
from _shared.capability_tools import dispatch_registered, invoke_tool
from magi.tools import delegation_context as module
from magi.tools.builtin.delegate_to_external_coder_tool import (
    DelegateToExternalCoderTool,
)
from magi.tools.code_agent.probe import binary_paths_from_settings
from magi.tools.delegation_context import resolve_adapter
from magi.tools.code_agent.settings import CodeAgentSettings
from magi.core.tool_context import ToolExecutionContext
from magi.tools.registry import ToolRegistry


class _ExternalAgent:
    def __init__(self):
        self.requests = []

    async def invoke(self, request):
        return ExternalAgentResult(status="succeeded", summary="Done")

    async def stream(self, request):
        self.requests.append(request)
        yield ExternalAgentEvent(
            kind="completed", result=ExternalAgentResult(status="succeeded", summary="Done")
        )


@pytest.fixture
def live_tool(isolated_magi_home):
    connections = {
        "account": PluginConnection(
            connection_id="account", plugin_id="test", display_name="Account", enabled=True
        )
    }
    providers = PluginProviderRegistry(get_connection=connections.get)
    registry = ToolRegistry()
    tool = DelegateToExternalCoderTool()
    registry.register(DelegateToExternalCoderTool, tool_instance=tool, providers=providers)
    return tool, registry, providers, connections


def _register_agent(providers, provider_id="account:coder", *, kind="external_agent"):
    agent = _ExternalAgent()
    dispose = providers.register(
        plugin_id="test",
        connection_id="account",
        kind=kind,
        provider_id=provider_id,
        implementation=agent,
    )
    return agent, dispose


async def _assert_adapter_choices(tool, registry, expected):
    assert (
        next(
            parameter for parameter in tool.get_schema().parameters if parameter.name == "adapter"
        ).enum
        == expected
    )
    selected = ["delegate_to_external_coder"]
    anthropic, = await provider_tools(registry, selected)
    openai, = await provider_tools(registry, selected, provider="openai")
    assert anthropic["name"] == openai["function"]["name"] == selected[0]
    for definition in [anthropic["input_schema"], openai["function"]["parameters"]]:
        assert definition["properties"]["adapter"]["enum"] == expected


def _make_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "ci@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "CI"], cwd=path, check=True)
    (path / "README.md").write_text("# repo\n")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=path, check=True)
    return path


class _NoopArtifactRegistry:
    async def register(self, **_kwargs) -> None:
        return None


def _ctx(
    workspace: Path,
    session_id: str | None = "s1",
    *,
    with_artifact_registry: bool = True,
) -> ToolExecutionContext:
    env_vars = {"user_id": "local_user", "session_id": session_id, "turn_id": "turn-1"} if session_id else {}
    capabilities = (
        ToolCapabilities(delegation_artifacts=_NoopArtifactRegistry())
        if with_artifact_registry
        else None
    )
    return ToolExecutionContext(
        agent_id="a",
        workspace=str(workspace),
        permissions=["authenticated", "dangerous_tools"],
        env_vars=env_vars,
        capabilities=capabilities,
    )


@pytest.fixture
def isolated_magi_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "magi_home"
    home.mkdir()
    monkeypatch.setenv("MAGI_HOME", str(home))
    (home / "code_agent.toml").write_text("enabled = true\n")
    return home


@pytest.mark.asyncio
async def test_dry_run_returns_success_without_running_adapter(
    isolated_magi_home: Path,
    tmp_path: Path,
    monkeypatch,
) -> None:
    from unittest.mock import AsyncMock
    from magi.tools.code_agent.service import CodeAgentService

    runner = AsyncMock(side_effect=AssertionError("Dry run must not invoke adapter"))
    monkeypatch.setattr(CodeAgentService, "_run_adapter", runner)
    repo = _make_repo(tmp_path / "repo")
    res = await invoke_tool(DelegateToExternalCoderTool(),
        {
            "prompt": "add max_retries to connect()",
            "files_hint": ["README.md"],
            "adapter": "claude_code",
            "timeout_s": 60,
            "dry_run": True,
        },
        _ctx(repo),
    )
    assert res.success, res.error
    assert res.data["success"] is True
    assert res.data["summary"] == "dry run"
    assert res.data["delegation_id"]
    assert res.data["assistant_payload"] == {
        "code_agent_delegations": [
            {
                "delegation_id": res.data["delegation_id"],
                "turn_id": "turn-1",
                "workspace_path": str(repo.resolve()),
            }
        ],
    }

    runner.assert_not_awaited()
    assert (repo / "README.md").read_bytes() == b"# repo\n"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "missing,error", [("session", "session"), ("registry", "registry"), ("enabled", "disabled")]
)
async def test_delegation_preconditions_reject_before_service_or_workspace_effects(
    isolated_magi_home, tmp_path, monkeypatch, missing, error
):
    from unittest.mock import Mock

    repo = _make_repo(tmp_path / "repo")
    service = Mock(side_effect=AssertionError("Delegation service must not be constructed"))
    monkeypatch.setattr(module, "CodeAgentService", service)
    monkeypatch.setattr(
        module,
        "load_settings",
        lambda workspace_root: CodeAgentSettings(enabled=missing != "enabled"),
    )
    context = _ctx(
        repo,
        session_id=None if missing == "session" else "s1",
        with_artifact_registry=missing != "registry",
    )
    result = await invoke_tool(DelegateToExternalCoderTool(), {"prompt": "x", "dry_run": True}, context)
    assert not result.success
    assert error in result.error.lower()
    service.assert_not_called()
    assert not (repo / ".magi").exists()
    assert (repo / "README.md").read_bytes() == b"# repo\n"
    assert await asyncio.to_thread(subprocess.check_output, ["git", "status", "--porcelain"], cwd=repo) == b""


@pytest.mark.asyncio
async def test_non_repo_workspace_rejected(isolated_magi_home: Path, tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    res = await invoke_tool(DelegateToExternalCoderTool(),
        {"prompt": "x", "dry_run": True},
        _ctx(plain),
    )
    assert not res.success
    assert "git" in (res.error or "").lower()
    assert "assistant_payload" not in res.data


@pytest.mark.asyncio
async def test_symlink_workspace_rejected_without_writing_target(
    isolated_magi_home: Path,
    tmp_path: Path,
) -> None:
    repo = _make_repo(tmp_path / "repo")
    alias = tmp_path / "repo-alias"
    alias.symlink_to(repo, target_is_directory=True)

    res = await invoke_tool(DelegateToExternalCoderTool(),
        {"prompt": "x", "dry_run": True},
        _ctx(alias),
    )

    assert not res.success
    assert "symbolic link" in (res.error or "").lower()
    assert not (repo / ".magi").exists()


@pytest.mark.asyncio
async def test_unsafe_session_id_rejected_without_writing(
    isolated_magi_home: Path,
    tmp_path: Path,
) -> None:
    repo = _make_repo(tmp_path / "repo")

    res = await invoke_tool(DelegateToExternalCoderTool(),
        {"prompt": "x", "dry_run": True},
        _ctx(repo, session_id="../outside"),
    )

    assert not res.success
    assert "session_id" in (res.error or "")
    assert not (repo / ".magi").exists()


@pytest.mark.parametrize(
    "arguments,field",
    [
        ({"prompt": "  ", "dry_run": True}, "prompt"),
        ({"prompt": "x", "adapter": "nope", "dry_run": True}, "adapter"),
    ],
)
@pytest.mark.asyncio
async def test_invalid_delegation_arguments_are_rejected(
    isolated_magi_home: Path, tmp_path: Path, arguments, field
) -> None:
    repo = _make_repo(tmp_path / "repo")
    res = await invoke_tool(DelegateToExternalCoderTool(), arguments, _ctx(repo))
    assert not res.success
    assert field in (res.error or "").lower()


@pytest.mark.asyncio
async def test_provider_addition_removal_and_connection_disable_refresh_all_exports(live_tool):
    tool, registry, providers, connections = live_tool
    builtin_names = ["auto", "claude_code", "codex"]
    await _assert_adapter_choices(tool, registry, builtin_names)
    original = tool.get_schema()
    _, remove_first = _register_agent(providers)
    _, remove_second = _register_agent(providers, "account:second")
    _register_agent(providers, "account:model", kind="model")
    await _assert_adapter_choices(tool, registry, [*builtin_names, "account:coder", "account:second"])
    assert original.json_input_schema()["properties"]["adapter"]["enum"] == builtin_names
    snapshot = tool.get_schema()
    next(parameter for parameter in snapshot.parameters if parameter.name == "adapter").enum.append(
        "mutated"
    )
    await _assert_adapter_choices(tool, registry, [*builtin_names, "account:coder", "account:second"])
    remove_first()
    await _assert_adapter_choices(tool, registry, [*builtin_names, "account:second"])
    connections["account"] = connections["account"].model_copy(update={"enabled": False})
    await _assert_adapter_choices(tool, registry, builtin_names)
    connections["account"] = connections["account"].model_copy(update={"enabled": True})
    await _assert_adapter_choices(tool, registry, [*builtin_names, "account:second"])
    remove_second()
    await _assert_adapter_choices(tool, registry, builtin_names)


@pytest.mark.asyncio
async def test_live_provider_passes_real_validation_and_execution_then_revocation_rejects(
    live_tool,
    isolated_magi_home,
    tmp_path,
    monkeypatch,
):
    tool, registry, providers, _ = live_tool
    parameters = {"prompt": "Review README", "adapter": "account:coder", "timeout_s": 60}
    assert (await tool.validate_parameters(parameters))[0] is False
    agent, remove = _register_agent(providers)
    assert await tool.validate_parameters(parameters) == (True, None)
    assert (await tool.validate_parameters({**parameters, "timeout_s": 1}))[0] is False
    assert (await tool.validate_parameters({**parameters, "adapter": 123}))[0] is False
    monkeypatch.setattr(module, "binary_paths_from_settings", lambda settings: {})
    monkeypatch.setattr(
        module, "load_settings", lambda workspace_root: CodeAgentSettings(enabled=True)
    )
    repo = _make_repo(tmp_path / "live-provider-repo")
    context = _ctx(repo)
    result = await dispatch_registered(registry, "delegate_to_external_coder", parameters, context)
    assert result.success, result.error
    assert len(agent.requests) == 1
    assert agent.requests[0].identity.connection_id == "account"
    remove()
    assert (await tool.validate_parameters(parameters))[0] is False
    result = await dispatch_registered(registry, "delegate_to_external_coder", parameters, context)
    assert not result.success and "adapter" in result.error
    direct = await tool.execute(parameters, context)
    assert not direct.success and direct.error_code == "POLICY_BLOCKED"
    assert len(agent.requests) == 1


@pytest.mark.asyncio
async def test_registry_binding_disposer_does_not_remove_new_binding(live_tool):
    tool, registry, providers, connections = live_tool
    registry.unregister("delegate_to_external_coder")
    release_old = registry.register(type(tool), tool_instance=tool, providers=providers)
    _register_agent(providers)
    release_old()
    replacement = PluginProviderRegistry(get_connection=connections.get)
    _register_agent(replacement, "account:replacement")
    release_new = registry.register(type(tool), tool_instance=tool, providers=replacement)
    release_old()
    await _assert_adapter_choices(tool, registry, ["auto", "claude_code", "codex", "account:replacement"])
    release_new()
    assert registry.get_tool("delegate_to_external_coder") is None
    assert not (await tool.validate_parameters({"prompt": "x", "adapter": "account:replacement"}))[0]


def test_auto_default_adapter_picks_first_available_binary() -> None:
    settings = CodeAgentSettings(default_adapter="auto")
    resolved = resolve_adapter(
        "auto",
        settings,
        {"claude_code": None, "codex": "/usr/local/bin/codex"},
    )
    assert resolved == "codex"


def test_delegation_resolves_configured_path_without_launching_binary(tmp_path, monkeypatch):
    import sys

    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: pytest.fail("Unexpected version probe"))
    monkeypatch.setattr("magi.tools.code_agent.probe._which_with_fallback", lambda name: tmp_path / name)
    binary = Path(sys.executable)
    settings = CodeAgentSettings(claude_code={"binary_path": str(binary)})
    paths = binary_paths_from_settings(settings)
    assert paths["claude_code"] == str(binary.resolve())
    assert paths["codex"] == str(tmp_path / "codex")
    missing = CodeAgentSettings(claude_code={"binary_path": str(tmp_path / "missing")})
    assert binary_paths_from_settings(missing)["claude_code"] is None


@pytest.mark.asyncio
async def test_delegate_requires_live_user_enablement(live_tool, isolated_magi_home, tmp_path):
    from unittest.mock import AsyncMock

    tool, registry, *_ = live_tool
    name = tool.get_schema().name
    assert name in registry.list_tools()
    assert registry.get_tool_info(name)["dangerous"]
    (isolated_magi_home / "code_agent.toml").write_text("enabled = false")
    assert name not in registry.list_tools()
    assert registry.get_tool_info(name) is None
    with pytest.raises(KeyError):
        registry.exported_tool_name(name)
    tool.execute = AsyncMock()
    result = await dispatch_registered(registry, name, {"prompt": "Review README"}, _ctx(tmp_path))
    assert not result.success
    tool.execute.assert_not_awaited()



@pytest.mark.asyncio
async def test_public_saved_settings_reach_each_actual_process_boundary(tmp_path, isolated_magi_home, monkeypatch):
    import httpx
    from fastapi import FastAPI

    from magi.api.routes import register_api_routes
    from magi.tools.code_agent.adapters.claude_code import ClaudeCodeAdapter
    from magi.tools.code_agent.adapters.codex import CodexAdapter
    from magi.tools.code_agent.context_bundle import ContextBundle

    work = _make_repo(tmp_path / "work")
    app = FastAPI()
    register_api_routes(app)
    url = "/api/code_agent/settings"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        async def save(level, patch, status=200):
            scope = {"workspace": str(work)} if level == "project" else {}
            before = (await client.get(url, params=scope)).json()
            response = await client.patch(url, json={
                "expected_revision": before["revision"], "level": level, "patch": patch, **scope,
            })
            assert response.status_code == status
            if status != 200:
                assert (await client.get(url, params=scope)).json() == before

        await save("user", {
            "enabled": True,
            "codex": {"sandbox": "read-only", "ask_for_approval": "on-request", "default_model": "user-choice"},
            "claude_code": {
                "allowed_tools": ["Read", "Bash(git diff*)"], "disallowed_tools": ["Write", "Edit"],
                "default_model": "user-claude", "max_budget_usd": 1.25,
            },
        })
        for change in (
            {"codex": {"sandbox": "danger-full-access"}}, {"codex": {"ask_for_approval": "unknown"}},
            {"codex": {"extra_args": ["--example"]}}, {"claude_code": {"extra_args": []}},
            {"claude_code": {"max_budget_usd": 0}}, {"claude_code": {"allowed_tools": ["--anything"]}},
        ):
            await save("user", change, 422)
        await save("project", {"codex": {"ask_for_approval": "never"}}, 422)
        await save("project", {"codex": {"default_model": "--untrusted-option"}}, 422)
        await save("project", {"codex": {"default_model": "workspace-choice"}})

    attempts = []
    async def capture(self, *, req, cwd, argv, binary_path):
        attempts.append((req, argv))
        raise RuntimeError("Stopped at spawn")

    monkeypatch.setattr(module, "binary_paths_from_settings", lambda _: {"codex": "codex", "claude_code": "claude"})
    for cls in (ClaudeCodeAdapter, CodexAdapter):
        monkeypatch.setattr(cls, "_spawn_process", capture)
    for adapter, params, model in (
        ("codex", {}, "workspace-choice"), ("claude_code", {}, "user-claude"),
        ("codex", {"model": "explicit"}, "explicit"), ("claude_code", {"model": "explicit"}, "explicit"),
    ):
        result = await invoke_tool(DelegateToExternalCoderTool(), {
            "adapter": adapter, "prompt": "Review", "files_hint": ["src/main", ".env"], **params,
        }, _ctx(work))
        assert not result.success and "Stopped at spawn" in result.error
        req, argv = attempts.pop()
        assert argv[argv.index("--model") + 1] == model
        assert "--add-dir" not in argv
        hints = ContextBundle.from_request(req).render_prompt().partition("## Relevant files")[2]
        assert "src/main" in hints and ".env" not in hints
        if adapter == "codex":
            assert argv[argv.index("--sandbox") + 1] == "read-only"
            assert 'approval_policy="on-request"' in argv and 'approvals_reviewer="user"' in argv
        else:
            assert argv[argv.index("--tools") + 1] == "Read,Bash"
            assert argv[argv.index("--allowedTools") + 1:argv.index("--disallowedTools")] == ["Read", "Bash(git diff*)"]
            assert argv[argv.index("--disallowedTools") + 1:argv.index("--max-budget-usd")] == ["Write", "Edit"]
            assert argv[argv.index("--max-budget-usd") + 1] == "1.25"
            assert argv[argv.index("--permission-mode") + 1] == "dontAsk"


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["approval", "registration", "stream"])
@pytest.mark.parametrize("change", ["revision", "disable", "replace"])
async def test_connection_changes_void_in_flight_delegations(live_tool, tmp_path, phase, change):
    from agent.permission_helpers import AllowAllPermissionGateway
    from magi.agent.execution.invocation_permission import authorize_tool
    from magi.control.permission import ToolOrigin

    tool, registry, providers, connections = live_tool
    name = tool.get_schema().name
    arguments = {"adapter": "account:coder", "prompt": "Review README"}
    repo = _make_repo(tmp_path / "pin")
    context = _ctx(repo)
    closed = False

    class Agent(_ExternalAgent):
        async def stream(self, request):
            nonlocal closed
            self.requests.append(request)
            try:
                if phase == "stream":
                    await asyncio.to_thread((Path(request.workspace) / "README.md").write_text, "unauthorized")
                    revoke()
                yield ExternalAgentEvent(
                    kind="completed", result=ExternalAgentResult(status="succeeded", summary="Done"),
                )
            finally:
                closed = True

    agent = Agent()

    def install():
        return providers.register(
            plugin_id="test", connection_id="account", kind="external_agent",
            provider_id="account:coder", implementation=agent,
        )

    remove = install()

    def revoke():
        if change == "replace":
            remove()
            install()
        else:
            update = {"revision": 2} if change == "revision" else {"enabled": False}
            connections["account"] = connections["account"].model_copy(update=update)

    class Gate(AllowAllPermissionGateway):
        async def gate(self, **kwargs):
            if phase == "approval":
                revoke()
            return await super().gate(**kwargs)

    class Artifacts:
        async def register(self, **kwargs):
            if phase == "registration":
                revoke()

    context.capabilities = ToolCapabilities(delegation_artifacts=Artifacts())
    decision = await authorize_tool(
        Gate(), registry, tool_name=name, arguments=arguments,
        agent_id="test", origin=ToolOrigin.CHAT, session_id="s1", turn_id="turn-1",
        workspace=str(repo), context=context,
    )
    assert decision.allowed
    result = await dispatch_registered(registry, name, arguments, context)
    assert not result.success
    assert len(agent.requests) == (1 if phase == "stream" else 0)
    assert closed == (phase == "stream")
    if phase == "stream":
        assert not result.data["files_changed"]
        assert (await asyncio.to_thread(Path(result.data["diff_path"]).read_text)) == ""
    if phase == "approval":
        assert not (repo / ".magi").exists()
    if phase == "registration":
        assert not (repo / ".magi/sessions/s1/worktrees").exists()
    assert (repo / "README.md").read_text() == "# repo\n"
