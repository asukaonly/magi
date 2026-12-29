"""
Tests for the refactored system-settings routing behavior.
"""

from _shared.capability_tools import dispatch_registered
from unittest.mock import Mock

import pytest

from magi.config.models import AppConfig, ProxyType
from magi.tools.builtin.system_settings_tool import SystemSettingsTool
from magi.tools.builtin.weather_tool import WeatherTool
from magi.tools.builtin.web_fetch_tool import WebFetchTool
from magi.tools.builtin.web_search_tool import WebSearchTool
from magi.config.memory_models import EmbeddingMode
from magi.core.tool_capabilities import ToolCapabilities
from magi.tools.registry import ToolRegistry
from magi.core.tool_context import ToolExecutionContext
from magi_plugin_sdk.tools import ToolResult, ToolErrorCode


def _context(refresh=None) -> ToolExecutionContext:
    return ToolExecutionContext(
        agent_id="test-agent", capabilities=ToolCapabilities(refresh_model_config=refresh or Mock()),
    )


def _registry() -> ToolRegistry:
    registry = ToolRegistry()
    for tool in (SystemSettingsTool, WeatherTool, WebSearchTool, WebFetchTool):
        registry.register(tool)
    return registry


async def _invoke(parameters, context) -> ToolResult:
    return await dispatch_registered(_registry(), "system-settings", parameters, context)


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["get", "set"])
@pytest.mark.parametrize("path", [
    "llm.timeout", "agent.memory.l4.enabled", "server.port", "features.skills",
    "tools.weather", "debug", "log_level", "user.llm.timeout", "app", "tool",
    "app.", "app..timeout", "tool..timeout", "tool.web-search", "tool.weather.",
    "app.__dict__", "app.llm. timeout", " app.llm.timeout", "app.llm.timeout ", 1,
    "app.tools", "app.tools.web_search.default_provider", "app.tools.web_fetch.allow_private_network",
])
async def test_explicit_scope_required_before_accessing_configuration(monkeypatch, action, path):
    def unexpected(*args, **kwargs):
        pytest.fail("Invalid settings addresses must never access configuration")

    monkeypatch.setattr("magi.tools.settings_context.get_config", unexpected)
    monkeypatch.setattr("magi.tools.settings_context.save_config", unexpected)
    result = await _invoke(
        {"action": action, "path": path, "value": "60"}, _context(),
    )
    expected = ToolErrorCode.INVALID_PATH if isinstance(path, str) else ToolErrorCode.INVALID_PARAMETERS
    assert not result.success and result.error_code == expected.value


@pytest.mark.asyncio
async def test_vector_storage_cannot_be_switched_by_running_agent():
    result = await _invoke(
        {"action": "set", "path": "app.agent.memory.vector_storage.backend", "value": "chroma"},
        _context(),
    )
    assert result.success is False
    assert result.error_code == ToolErrorCode.READ_ONLY.value


@pytest.mark.asyncio
async def test_list_contains_app_and_tool_paths():
    result = await _invoke({"action": "list"}, _context())

    assert result.success is True
    assert "app.llm.timeout" in result.data["available_paths"]
    assert [key for key in result.data["app_paths"] if key.startswith("app.tools.")] == ["app.tools.skills"]
    assert "tool.web-search.default_provider" in result.data["available_paths"]
    assert not any(path.startswith("tool.web-fetch.") for path in result.data["available_paths"])
    assert "tool.weather.providers.{provider}.api_key" in result.data["available_paths"]


@pytest.mark.asyncio
async def test_set_app_path_uses_save_config_with_type_conversion(monkeypatch):
    captured = {}
    refreshed = []

    fake_config = AppConfig()

    def fake_get_config():
        return fake_config

    def fake_save_config(updates):
        captured.update(updates)
        fake_config.llm.timeout = updates["llm.timeout"]
        return True

    monkeypatch.setattr("magi.tools.settings_context.get_config", fake_get_config)
    monkeypatch.setattr("magi.tools.settings_context.save_config", fake_save_config)

    result = await _invoke(
        {"action": "set", "path": "app.llm.timeout", "value": "120"},
        _context(lambda: refreshed.append(fake_config)),
    )

    assert result.success is True
    assert captured == {"llm.timeout": 120}
    assert refreshed == [fake_config]
    assert result.data["results"][0]["status"] == "pass"


def _local_embedding_settings_config():
    config = AppConfig()
    config.agent.memory.embedding.mode = EmbeddingMode.LOCAL
    config.agent.memory.embedding.local.managed_model_id = "model-a"
    return config


@pytest.mark.asyncio
async def test_set_embedding_app_path_stops_rebuild_before_save_and_resumes_after_refresh(
    monkeypatch,
):
    current = _local_embedding_settings_config()
    calls = []

    class RebuildManager:
        async def pause_starts_and_cancel_all(self):
            calls.append("pause")
            return 1

        async def resume_starts(self):
            calls.append("resume")

    monkeypatch.setattr(
        "magi.tools.settings_context.get_config",
        lambda: current,
    )
    monkeypatch.setattr(
        "magi.tools.settings_context.require_embedding_rebuild_manager",
        lambda: RebuildManager(),
    )
    monkeypatch.setattr(
        "magi.tools.settings_context.save_config",
        lambda updates: calls.append(("save", updates)) or True,
    )

    result = await _invoke(
        {
            "action": "set",
            "path": "app.agent.memory.embedding.local.managed_model_id",
            "value": "model-b",
        },
        _context(lambda: calls.append("refresh")),
    )

    assert result.success is True
    assert calls == [
        "pause",
        (
            "save",
            {"agent.memory.embedding.local.managed_model_id": "model-b"},
        ),
        "refresh",
        "resume",
    ]


@pytest.mark.asyncio
async def test_set_embedding_app_path_resumes_rebuild_when_save_fails(monkeypatch):
    current = _local_embedding_settings_config()
    calls = []

    class RebuildManager:
        async def pause_starts_and_cancel_all(self):
            calls.append("pause")
            return 1

        async def resume_starts(self):
            calls.append("resume")

    monkeypatch.setattr(
        "magi.tools.settings_context.get_config",
        lambda: current,
    )
    monkeypatch.setattr(
        "magi.tools.settings_context.require_embedding_rebuild_manager",
        lambda: RebuildManager(),
    )
    monkeypatch.setattr(
        "magi.tools.settings_context.save_config",
        lambda _updates: calls.append("save") or False,
    )

    result = await _invoke(
        {
            "action": "set",
            "path": "app.agent.memory.embedding.local.managed_model_id",
            "value": "model-b",
        },
        _context(lambda: calls.append("refresh")),
    )

    assert result.success is False
    assert result.error_code == ToolErrorCode.SAVE_FAILED.value
    assert calls == ["pause", "save", "resume"]


@pytest.mark.asyncio
async def test_set_app_enum_path_rejects_invalid_value(monkeypatch):

    fake_config = AppConfig()
    fake_config.network.proxy_type = ProxyType.HTTP

    def fake_get_config():
        return fake_config

    def fake_save_config(_updates):
        raise AssertionError("save_config should not be called for invalid enum values")

    monkeypatch.setattr("magi.tools.settings_context.get_config", fake_get_config)
    monkeypatch.setattr("magi.tools.settings_context.save_config", fake_save_config)

    result = await _invoke(
        {"action": "set", "path": "app.network.proxy_type", "value": "none"},
        _context(),
    )

    assert result.success is False
    assert result.error_code == ToolErrorCode.TYPE_ERROR.value
    assert "Type conversion failed" in result.error


@pytest.mark.parametrize(
    "tool_name,tool_class,setting_path,value",
    [
        ("web-search", WebSearchTool, "providers.brave.api_key", "test-key"),
        ("weather", WeatherTool, "default_provider", "qweather"),
    ],
)
@pytest.mark.asyncio
async def test_setting_is_written_only_for_a_registered_owner(tool_name, tool_class, setting_path, value):
    registry = ToolRegistry()
    registry.register(SystemSettingsTool)
    command = {"action": "set", "path": f"tool.{tool_name}.{setting_path}", "value": value}
    denied = await dispatch_registered(registry, "system-settings", command, _context())
    assert not denied.success and denied.error_code == "TOOL_NOT_FOUND"
    remove = registry.register(tool_class)
    saved = await dispatch_registered(registry, "system-settings", command, _context())
    assert saved.success and saved.data["results"][0]["matched"]
    remove()
    assert not (await dispatch_registered(registry, "system-settings", command, _context())).success


@pytest.mark.parametrize(
    "secret,expected_value,configured",
    [
        pytest.param("canary-do-not-return-this-key", "***MASKED***", True, id="configured"),
        pytest.param(None, None, False, id="missing"),
        pytest.param("", None, False, id="empty"),
    ],
)
@pytest.mark.asyncio
async def test_get_sensitive_path_masks_configured_secret(
    monkeypatch, secret, expected_value, configured
):
    config = AppConfig()
    config.tools.web_search.providers["brave"].api_key = secret
    monkeypatch.setattr("magi.tools.settings_context.get_config", lambda: config)
    result = await _invoke(
        {"action": "get", "path": "tool.web-search.providers.brave.api_key"},
        _context(),
    )
    assert result.success is True
    assert result.data["sensitive"] is True
    assert result.data["configured"] is configured
    assert result.data["value"] == expected_value
    assert "canary-do-not-return-this-key" not in str(result)
    assert config.tools.web_search.providers["brave"].api_key == secret


@pytest.mark.parametrize("tool_class", [WeatherTool, WebSearchTool, WebFetchTool])
def test_public_tool_schema_excludes_configuration_and_secrets(tool_class):
    parameters = {item.name for item in tool_class().get_schema().parameters}
    assert parameters
    assert parameters.isdisjoint({"action", "config_action", "api_key"})


def _gate_for_setting(result, earlier=()):
    from magi.agent.execution.completion_gate import CompletionGate
    from magi.agent.execution.completion_policy import CompletionPolicy
    from magi.agent.execution.evidence import ToolExecutionEvidence

    from magi.agent.execution.tool_invocation_service import _effect_state_from_result

    return CompletionGate().evaluate(
        policy=CompletionPolicy(), repair_iterations=0,
        evidence=[*earlier, ToolExecutionEvidence(
            tool_name="system-settings", success=result.success, effect_class="local_write",
            replay_policy="reconcilable", result=result.data, effect_state=_effect_state_from_result(result),
        )],
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("path,value", [
    ("app.diagnostics.full_content_logging_enabled", "false"),
    ("tool.weather.default_provider", "qweather"),
    ("tool.web-search.providers.brave.api_key", "secret-setting-readback-canary"),
])
async def test_real_settings_save_readback_satisfies_only_its_own_completion(path, value):
    from magi.agent.execution.contracts import CompletionOutcome
    from magi.agent.execution.evidence import ToolExecutionEvidence

    result = await _invoke({"action": "set", "path": path, "value": value}, _context())
    assert result.success, result.error
    assert result.data["results"][0]["status"] == "pass"
    assert _gate_for_setting(result).outcome is CompletionOutcome.COMPLETE
    assert "secret-setting-readback-canary" not in str(result)
    unknown = ToolExecutionEvidence(
        tool_name="unknown_plugin", success=True, effect_class="unknown", replay_policy="unknown"
    )
    decision = _gate_for_setting(result, [unknown])
    assert decision.outcome is CompletionOutcome.BLOCKED
    assert decision.reason_code == "unverified_effect"
    file_write = ToolExecutionEvidence(
        tool_name="file_write", success=True, effect_class="local_write", replay_policy="reconcilable",
        result={"validation_targets": [{"path": "/workspace/a.py", "content_sha256": "a" * 64}]},
    )
    assert _gate_for_setting(result, [file_write]).reason_code == "validation_required"


@pytest.mark.asyncio
async def test_save_acknowledgement_without_matching_readback_cannot_complete(monkeypatch):
    config = AppConfig()
    monkeypatch.setattr("magi.tools.settings_context.get_config", lambda: config)
    monkeypatch.setattr("magi.tools.settings_context.save_config", lambda _: True)
    result = await _invoke(
        {"action": "set", "path": "app.llm.timeout", "value": "120"}, _context()
    )
    assert result.success
    assert result.data["results"][0]["status"] == "fail"
    assert _gate_for_setting(result).reason_code == "validation_failed"


@pytest.mark.asyncio
async def test_typed_value_is_verified_after_conversion():
    result = await _invoke(
        {"action": "set", "path": "app.diagnostics.full_content_logging_enabled", "value": "true"}, _context()
    )
    assert result.success and result.data["value"] is True
    assert result.data["results"][0]["status"] == "pass"


@pytest.mark.asyncio
@pytest.mark.parametrize("path,value,code", [
    ("app.llm", "{}", "PATH_NOT_FOUND"),
    ("app.llm.model_dump", "{}", "PATH_NOT_FOUND"),
    ("app.llm.timeout", "0", "TYPE_ERROR"),
    ("app.network.port", "65536", "TYPE_ERROR"),
    ("app.plugins.scan_paths", "[]", "READ_ONLY"),
    ("app.agent.memory.owner_channel_refs", "[]", "READ_ONLY"),
    ("app.agent.memory.external_memory_use", "chat_association", "READ_ONLY"),
    ("app.structured_storage.chat.provider_id", "other", "READ_ONLY"),
    ("tool.weather.providers.qweather.foo.api_key", "example", "UNSUPPORTED_PATH"),
    ("tool.weather.providers.unknown.api_key", "example", "UNSUPPORTED_PATH"),
])
async def test_rejects_unknown_addresses_constraints_and_privileged_surfaces(monkeypatch, path, value, code):
    save = Mock()
    monkeypatch.setattr("magi.tools.settings_context.save_config", save)
    result = await _invoke({"action": "set", "path": path, "value": value}, _context())
    assert not result.success and result.error_code == code
    assert result.metadata["effect_state"] == "none"
    save.assert_not_called()


@pytest.mark.asyncio
async def test_only_real_provider_owners_can_publish_settings():
    class Replacement(WeatherTool):
        pass

    registry = ToolRegistry()
    registry.register(SystemSettingsTool)
    registry.register(Replacement)
    catalog = await dispatch_registered(registry, "system-settings", {"action": "list"}, _context())
    assert catalog.success and catalog.data["tool_paths"] == []
    denied = await dispatch_registered(registry, "system-settings", {
        "action": "set", "path": "tool.weather.default_provider", "value": "qweather",
    }, _context())
    assert not denied.success and denied.error_code == "UNSUPPORTED_PATH"


@pytest.mark.asyncio
@pytest.mark.parametrize("race", ["config", "authorization", "owner"])
async def test_admission_is_rechecked_after_planning_a_change(monkeypatch, race):
    current = AppConfig()
    save = Mock()
    monkeypatch.setattr("magi.tools.settings_context.get_config", lambda: current)
    monkeypatch.setattr("magi.tools.settings_context.save_config", save)
    registry = ToolRegistry()
    registry.register(SystemSettingsTool)
    remove = registry.register(WeatherTool)
    visits = []

    async def before():
        visits.append(True)
        if len(visits) == 2:
            if race == "owner":
                remove()
                registry.register(WeatherTool)
            elif race == "config":
                current.network.port += 1
            else:
                raise PermissionError("Access revoked")

    result = await dispatch_registered(registry, "system-settings", {
        "action": "set", "path": "tool.weather.default_provider", "value": "qweather",
    }, _context().model_copy(update={"before_dispatch": before}))
    assert len(visits) == 2
    assert not result.success and result.error_code == "POLICY_BLOCKED"
    assert result.metadata["effect_state"] == "none"
    save.assert_not_called()


@pytest.mark.asyncio
async def test_proxy_secret_readback_and_clear_never_publish_the_value():
    from magi.config import reload_config

    canary = "proxy-secret-never-publish"
    path = "app.network.password"
    for value in (canary, ""):
        written = await _invoke({"action": "set", "path": path, "value": value}, _context())
        assert written.success and written.data["results"][0]["matched"]
        assert reload_config().network.password == value
        read = await _invoke({"action": "get", "path": path}, _context())
        assert read.success and read.data["configured"] == bool(value)
        assert read.data["value"] == written.data["value"] == ("***MASKED***" if value else None)
        catalog = await _invoke({"action": "list"}, _context())
        assert canary not in str((written, read, catalog))


@pytest.mark.asyncio
async def test_refresh_failure_reports_persisted_effect_but_fails_completion():
    from magi.config import reload_config

    result = await _invoke(
        {"action": "set", "path": "app.llm.timeout", "value": "119"},
        _context(Mock(side_effect=RuntimeError("refresh failed"))),
    )
    assert reload_config().llm.timeout == 119
    assert not result.success and result.error_code == "RUNTIME_REFRESH_FAILED"
    assert result.metadata["effect_state"] == "committed" and result.data["results"][0]["matched"]
    assert _gate_for_setting(result).reason_code == "failed_after_commit"


@pytest.mark.asyncio
async def test_typed_enum_and_list_round_trip_through_yaml():
    from magi.config import reload_config

    for path, value in (("app.network.proxy_type", "socks5"), ("app.tools.skills", '["one", "two"]')):
        result = await _invoke({"action": "set", "path": path, "value": value}, _context())
        assert result.success and result.data["results"][0]["matched"]
    config = reload_config()
    assert config.network.proxy_type is ProxyType.SOCKS5
    assert config.tools.skills == ["one", "two"]


@pytest.mark.asyncio
async def test_failed_refresh_interrupts_the_actual_batch(runtime_paths_with_schema, monkeypatch):
    import json
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from agent.agent_run_helpers import run_agent
    from agent.permission_helpers import AllowAllPermissionGateway
    from magi.agent.background import BackgroundTaskStore
    from magi.agent.execution.function_calling import FunctionCallingOrchestrator, ToolCall
    from magi.agent.turn_input import UserTurnInput
    from magi.config import reload_config
    from magi.llm.model_context import ModelContextProfile, ResolvedModel

    registry = _registry()
    registry.bind_tool_effect_ledger(BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path)))
    model = ResolvedModel(
        SimpleNamespace(model_name="offline", provider_name="test"), ModelContextProfile("test", "offline", 32000, 2048),
    )
    host = FunctionCallingOrchestrator(
        tool_registry=registry, active_model_provider=lambda: model, permission_gateway=AllowAllPermissionGateway(),
    )
    refresh = Mock(side_effect=RuntimeError("private-refresh-error"))
    monkeypatch.setattr(
        "magi.agent.execution.function_calling._registered_tool_execution.build_tool_capabilities",
        lambda: ToolCapabilities(refresh_model_config=refresh),
    )
    calls = [
        ToolCall(id=value, name="system-settings", arguments={"action": "set", "path": "app.llm.timeout", "value": value})
        for value in ("108", "109")
    ]
    respond = AsyncMock(side_effect=[{
        "assistant_message": {"role": "assistant", "content": "", "tool_calls": [
            {"id": call.id, "type": "function", "function": {
                "name": call.name, "arguments": json.dumps(call.arguments),
            }} for call in calls
        ]},
        "tool_calls": calls,
    }])
    monkeypatch.setattr(host, "_call_llm_with_tools", respond)
    result = await run_agent(
        host, turn=UserTurnInput(text="Set the timeout to 108"), user_id="owner", session_id="session",
        system_prompt="Configure the timeout", selected_tools=["system-settings"],
    )
    assert result.status == "blocked" and result.failure_reason == "failed_after_commit"
    assert result.effects.applied == 1 and not result.effects.uncertain
    assert "private-refresh-error" not in result.content
    assert "refresh" in result.content or "刷新" in result.content
    assert reload_config().llm.timeout == 108
    refresh.assert_called_once()
    respond.assert_awaited_once()
