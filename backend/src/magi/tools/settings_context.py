"""Own the declared settings surface, persisted readback and live runtime refresh."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from copy import deepcopy
from typing import TYPE_CHECKING, Any

from magi_plugin_sdk.async_cleanup import finish_cleanup
from magi_plugin_sdk.capability_tools import CapabilityServices
from magi_plugin_sdk.tools import ToolErrorCode, ToolResult

from magi.config import get_config, save_config
from magi.config.embedding_coordination import (
    get_embedding_config_update_lock, pause_rebuilds_for_embedding_config_change, require_embedding_rebuild_manager,
)
from magi.config.loader import config_write_guard
from magi.config.models import AppConfig
from magi.core.tool_context import ToolExecutionContext

from .builtin.system_settings_paths import SettingsPath
from .providers.catalog import INFORMATION_TOOLS, provider_catalog
from .settings_values import Setting, app_specs
from .tool_settings import provider_setting, published_specs

if TYPE_CHECKING:
    from .invocation_context import InvocationScope
    from .registry import ToolRegistry


def _list_settings(registry: ToolRegistry) -> ToolResult:
    app = app_specs()
    tools = [
        {**spec.model_dump(), "path": f"tool.{name}.{spec.path}", "tool": name, "scope": "tool"}
        for name in registry.list_tools()
        if (tool := registry.get_tool(name)) is not None
        if type(tool) in INFORMATION_TOOLS
        for spec in published_specs(tool, provider_catalog(tool, plugins=registry.providers_for(tool)))
    ]
    app_paths = [item["path"] for item in app]
    tool_paths = [item["path"] for item in tools]
    return ToolResult(success=True, data={
        "app_paths": app_paths, "tool_paths": tool_paths, "app_specs": app, "tool_specs": tools,
        "available_paths": sorted(app_paths + tool_paths),
    })


def _reject(code: ToolErrorCode, message: str) -> ToolResult:
    return ToolResult(success=False, error_code=code.value, error=message, metadata={"effect_state": "none"})


def _save(setting: Setting, current: AppConfig, proposed: AppConfig) -> ToolResult:
    expected = setting.value(proposed)
    with config_write_guard():
        if get_config() != current:
            return _reject(ToolErrorCode.POLICY_BLOCKED, "The configuration changed before saving.")
        if not save_config({setting.key: setting.persisted_value(proposed)}):
            return _reject(ToolErrorCode.SAVE_FAILED, "Failed to save configuration.")
        saved = get_config()
        try:
            matched = setting.value(saved) == expected
        except (AttributeError, KeyError):
            matched = False
    data = {"path": setting.address.path, "scope": setting.address.scope, **setting.verification(matched)}
    if setting.address.tool_name:
        data["tool"] = setting.address.tool_name
    if matched:
        data.update(setting.projection(saved))
    return ToolResult(success=True, data=data)


async def _commit(
    setting: Setting, current: AppConfig, proposed: AppConfig, refresh: Callable[[], None] | None,
) -> ToolResult:
    result = await asyncio.to_thread(_save, setting, current, proposed)
    if result.success and refresh is not None:
        try:
            refresh()
        except Exception:
            return ToolResult(
                success=False, error_code="RUNTIME_REFRESH_FAILED",
                error="Configuration was saved but runtime refresh failed.",
                data=result.data, metadata={"effect_state": "committed"},
            )
    return result


async def _apply(
    registry: ToolRegistry, host: ToolExecutionContext, parameters: dict[str, Any],
) -> ToolResult:
    if parameters["action"] == "list":
        return _list_settings(registry)
    address = SettingsPath.parse(parameters["path"])
    catalog = None
    active = None
    provider = None
    if address.tool_name:
        tool = registry.get_tool(address.tool_name)
        if tool is None or tool.get_schema().name != address.tool_name:
            return _reject(ToolErrorCode.TOOL_NOT_FOUND, "Setting owner is not registered.")
        active = registry.registration_guard(tool)
        try:
            if type(tool) in INFORMATION_TOOLS:
                catalog = provider_catalog(tool, plugins=registry.providers_for(tool))
            provider = provider_setting(tool, address.target_path, catalog)
        except ValueError:
            return _reject(ToolErrorCode.UNSUPPORTED_PATH, "The tool does not publish that field.")

    async with get_embedding_config_update_lock():
        current = await asyncio.to_thread(lambda: get_config().model_copy(deep=True))
        try:
            setting = Setting.resolve(current, address, provider)
        except KeyError:
            return _reject(ToolErrorCode.PATH_NOT_FOUND, "Setting is not available.")
        if parameters["action"] == "get":
            return ToolResult(success=True, data={
                "path": address.path, "scope": address.scope, "tool": address.tool_name, **setting.projection(current),
            })
        if setting.read_only:
            return _reject(ToolErrorCode.READ_ONLY, "The selected setting is read-only.")
        refresh = None
        if address.scope == "app":
            refresh = host.capabilities.refresh_model_config if host.capabilities else None
            if refresh is None:
                return _reject(ToolErrorCode.POLICY_BLOCKED, "Live configuration refresh is unavailable.")
        try:
            proposed = setting.propose(current, parameters["value"])
        except (KeyError, ValueError, TypeError):
            return _reject(ToolErrorCode.TYPE_ERROR, "Type conversion failed for the declared setting.")
        async with pause_rebuilds_for_embedding_config_change(
            current_config=current, proposed_config=proposed, manager_factory=require_embedding_rebuild_manager,
        ):
            if host.before_dispatch is not None:
                try:
                    await host.before_dispatch()
                except (PermissionError, RuntimeError):
                    return _reject(ToolErrorCode.POLICY_BLOCKED, "Setting authorization expired before saving.")
            if (active is not None and not active()) or (catalog is not None and not catalog.current()):
                return _reject(ToolErrorCode.POLICY_BLOCKED, "Setting owner changed before saving.")
            return await finish_cleanup(_commit(setting, current, proposed, refresh))


def settings_service(
    scope: InvocationScope, registry: ToolRegistry, host: ToolExecutionContext, parameters: dict[str, Any],
) -> CapabilityServices:
    payload = deepcopy(parameters)

    async def manage() -> ToolResult:
        return await _apply(registry, host, payload)

    return CapabilityServices(manage_setting=scope.once(manage))
