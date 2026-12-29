"""Action handlers for the system-settings tool."""

from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from ..schema import ToolErrorCode, ToolExecutionContext, ToolResult
from ...core.logger import get_logger
from .system_settings_paths import SettingsPath
from .system_settings_utils import (
    _get_nested_value,
    _is_read_only_field,
    _is_sensitive_field,
    _serialize_value,
)

logger = get_logger(__name__, category="TOOLS")


def _facade_config_api() -> Any:
    from . import system_settings_tool

    return system_settings_tool


class SystemSettingsActionsMixin:
    """List, read, and update app/tool configuration values."""

    def _handle_list(self) -> ToolResult:
        """Handle list action."""
        config_api = _facade_config_api()
        app_specs = [
            item for item in config_api.list_app_config_specs(prefix="app")
            if SettingsPath.belongs_to_app(item.path)
        ]
        tool_specs = self._collect_tool_specs()
        available_paths = sorted(
            [item.path for item in app_specs] + [item["path"] for item in tool_specs]
        )

        config_path = str(config_api.get_config_file_path())

        return ToolResult(
            success=True,
            data={
                "app_paths": [item.path for item in app_specs],
                "tool_paths": [item["path"] for item in tool_specs],
                "app_specs": [item.model_dump() for item in app_specs],
                "tool_specs": tool_specs,
                "available_paths": available_paths,
                "config_file": config_path,
                "summary": (
                    f"Config file: {config_path}. Found {len(app_specs)} app paths and "
                    f"{len(tool_specs)} tool paths. Use 'set' to update."
                ),
            },
        )

    async def _handle_get(self, parsed: SettingsPath, context: ToolExecutionContext) -> ToolResult:
        """Read the permitted value without releasing secret material."""
        if _is_sensitive_field(parsed.path):
            return self._get_sensitive_value(parsed)
        if parsed.scope == "app":
            return self._get_app_value(parsed)
        return await self._get_tool_value(parsed, context)

    @staticmethod
    def _get_sensitive_value(parsed: SettingsPath) -> ToolResult:
        config = _facade_config_api().get_config()
        config_path = parsed.target_path
        if parsed.scope == "tool":
            tool_config_name = str(parsed.tool_name or "").replace("-", "_")
            config_path = f"tools.{tool_config_name}.{parsed.target_path}"

        success, value, error = _get_nested_value(config, config_path)
        if not success:
            return ToolResult(
                success=False,
                error=error,
                error_code=ToolErrorCode.PATH_NOT_FOUND.value,
            )

        configured = bool(str(value).strip()) if value is not None else False
        return ToolResult(
            success=True,
            data={
                "path": parsed.path,
                "value": "***MASKED***" if configured else None,
                "configured": configured,
                "sensitive": True,
                "scope": parsed.scope,
                "tool": parsed.tool_name if parsed.scope == "tool" else None,
            },
        )

    @staticmethod
    def _get_app_value(parsed: SettingsPath) -> ToolResult:
        config = _facade_config_api().get_config()
        success, value, error = _get_nested_value(config, parsed.target_path)
        if not success:
            return ToolResult(
                success=False,
                error=error,
                error_code=ToolErrorCode.PATH_NOT_FOUND.value,
            )
        return ToolResult(
            success=True,
            data={
                "path": parsed.path,
                "value": _serialize_value(value, mask_secrets=True),
                "type": type(value).__name__,
                "scope": "app",
            },
        )

    async def _get_tool_value(
        self,
        parsed: SettingsPath,
        context: ToolExecutionContext,
    ) -> ToolResult:
        from ..registry import tool_registry

        tool = tool_registry.get_tool(parsed.tool_name)
        if not tool:
            return ToolResult(
                success=False,
                error=f"Tool '{parsed.tool_name}' not found",
                error_code=ToolErrorCode.TOOL_NOT_FOUND.value,
            )

        tool_result = await tool.get_config_value(parsed.target_path, context)
        if not tool_result.success:
            return ToolResult(
                success=False,
                error=tool_result.error,
                error_code=tool_result.error_code or "READ_FAILED",
                data=tool_result.data,
            )

        return ToolResult(
            success=True,
            data={
                "path": parsed.path,
                "value": _serialize_value(tool_result.data, mask_secrets=True),
                "scope": "tool",
                "tool": parsed.tool_name,
            },
        )

    async def _handle_set(
        self, parsed: SettingsPath, value: str, context: ToolExecutionContext,
    ) -> ToolResult:
        """Route one validated address to its owning configuration writer."""
        if _is_read_only_field(parsed.path):
            return ToolResult(
                success=False, error=f"Field '{parsed.path}' is read-only",
                error_code=ToolErrorCode.READ_ONLY.value,
            )
        if parsed.scope == "app":
            return await self._set_app_value(parsed, value)
        return await self._set_tool_value(parsed, value, context)

    async def _set_app_value(
        self,
        parsed: SettingsPath,
        value: Optional[str],
    ) -> ToolResult:
        config_api = _facade_config_api()
        async with config_api.get_embedding_config_update_lock():
            current_config = config_api.get_config()
            converted_value = self._convert_app_value(
                parsed.target_path,
                value,
                config=current_config,
            )
            if isinstance(converted_value, ToolResult):
                return converted_value

            try:
                proposed_config = config_api.clone_config_with_update(
                    current_config,
                    parsed.target_path,
                    converted_value,
                )
            except (AttributeError, KeyError, TypeError, ValueError) as exc:
                logger.error(
                    "system-settings set failed to prepare app config",
                    path=parsed.path,
                    config_path=parsed.target_path,
                    error=str(exc),
                )
                return ToolResult(
                    success=False,
                    error="Failed to prepare configuration update",
                    error_code=ToolErrorCode.SAVE_FAILED.value,
                )

            async with config_api.pause_rebuilds_for_embedding_config_change(
                current_config=current_config,
                proposed_config=proposed_config,
                manager_factory=config_api.get_embedding_rebuild_manager,
            ):
                if config_api.save_config({parsed.target_path: converted_value}):
                    try:
                        config_api.refresh_runtime_llm_config(config_api.get_config())
                    except Exception as exc:
                        logger.exception(
                            "system-settings runtime refresh failed after app config save",
                            path=parsed.path,
                            config_path=parsed.target_path,
                            error=str(exc),
                        )
                        return ToolResult(
                            success=False,
                            error="Configuration was saved but the runtime refresh failed",
                            error_code="RUNTIME_REFRESH_FAILED",
                        )

                    logger.info(
                        "system-settings set saved (app scope)",
                        path=parsed.path,
                        config_path=parsed.target_path,
                        value_type=type(converted_value).__name__,
                    )
                    found, saved_value, _ = _get_nested_value(
                        config_api.get_config(), parsed.target_path
                    )
                    return ToolResult(
                        success=True,
                        data={
                            "path": parsed.path,
                            "new_value": _serialize_value(
                                converted_value,
                                mask_secrets=_is_sensitive_field(parsed.path),
                            ),
                            "config_file": str(config_api.get_config_file_path()),
                            "message": f"Saved to {config_api.get_config_file_path()}",
                            "scope": "app",
                            **_settings_validation(
                                parsed.path, found and saved_value == converted_value
                            ),
                        },
                    )

        logger.error(
            "system-settings set failed (app scope)",
            path=parsed.path,
            config_path=parsed.target_path,
        )
        return ToolResult(
            success=False,
            error="Failed to save configuration",
            error_code=ToolErrorCode.SAVE_FAILED.value,
        )

    def _convert_app_value(
        self,
        config_path: str,
        value: Optional[str],
        *,
        config: Any | None = None,
    ) -> Any | ToolResult:
        config = config if config is not None else _facade_config_api().get_config()
        success, current_value, _ = _get_nested_value(config, config_path)
        try:
            if success and current_value is not None:
                return self._convert_value(value, current_value)
            return value
        except ValueError as e:
            return ToolResult(
                success=False,
                error=f"Type conversion failed: {str(e)}",
                error_code=ToolErrorCode.TYPE_ERROR.value,
            )

    async def _set_tool_value(
        self,
        parsed: SettingsPath,
        value: Optional[str],
        context: ToolExecutionContext,
    ) -> ToolResult:
        from ..registry import tool_registry

        tool = tool_registry.get_tool(parsed.tool_name)
        if not tool:
            logger.warning(
                "system-settings set rejected (tool not found)",
                path=parsed.path,
                tool=parsed.tool_name,
            )
            return ToolResult(
                success=False,
                error=f"Tool '{parsed.tool_name}' not found",
                error_code=ToolErrorCode.TOOL_NOT_FOUND.value,
            )

        update_result = await tool.update_config(parsed.target_path, value, context)
        if not update_result.success:
            logger.error(
                "system-settings set failed (tool scope)",
                path=parsed.path,
                tool=parsed.tool_name,
                error_code=update_result.error_code,
                error=update_result.error,
            )
            return ToolResult(
                success=False,
                error=update_result.error,
                error_code=update_result.error_code or "UPDATE_FAILED",
                data=update_result.data,
            )

        logger.info(
            "system-settings set saved (tool scope)",
            path=parsed.path,
            tool=parsed.tool_name,
            result_keys=(
                list(update_result.data.keys()) if isinstance(update_result.data, dict) else []
            ),
        )

        if _is_sensitive_field(parsed.path):
            config_path = f"tools.{str(parsed.tool_name).replace('-', '_')}.{parsed.target_path}"
            found, saved_value, _ = _get_nested_value(_facade_config_api().get_config(), config_path)
        else:
            readback = await tool.get_config_value(parsed.target_path, context)
            found, saved_value = readback.success, readback.data
        expected = value
        if isinstance(update_result.data, dict):
            field = parsed.target_path.rsplit(".", 1)[-1]
            expected = update_result.data.get("value", update_result.data.get(field, value))
        try:
            if saved_value is not None and not isinstance(expected, type(saved_value)):
                expected = self._convert_value(expected, saved_value)
        except (TypeError, ValueError, AttributeError):
            found = False
        return ToolResult(
            success=True,
            data={
                "path": parsed.path,
                "scope": "tool",
                "tool": parsed.tool_name,
                "result": _serialize_value(update_result.data, mask_secrets=True),
                **_settings_validation(parsed.path, found and saved_value == expected),
            },
        )

    def _convert_value(self, value: str, current_value: Any) -> Any:
        """Convert string value to appropriate type."""
        target_type = type(current_value)

        if target_type is bool:
            if value.lower() in ("true", "1", "yes", "on"):
                return True
            elif value.lower() in ("false", "0", "no", "off"):
                return False
            else:
                raise ValueError(f"Cannot convert '{value}' to boolean")

        if target_type is int:
            return int(value)

        if target_type is float:
            return float(value)

        if isinstance(current_value, Enum):
            return target_type(value)

        if target_type is list:
            import json

            try:
                return json.loads(value)
            except json.JSONDecodeError:
                return [item.strip() for item in value.split(",")]

        return value


def _settings_validation(path: str, matched: bool) -> dict[str, Any]:
    """Report a save/readback comparison without exposing secret values or hashes."""
    target = f"settings://{path}"
    return {
        "validation_targets": [{"path": target, "expected_state": "saved"}],
        "results": [{
            "path": target,
            "verifier": "settings.readback",
            "check_kind": "settings",
            "status": "pass" if matched else "fail",
            "matched": matched,
        }],
    }


__all__ = ["SystemSettingsActionsMixin"]
