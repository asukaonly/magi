"""
System Settings Tool - Unified app/tool configuration entrypoint.
"""

from __future__ import annotations

from typing import Any

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool
from magi_plugin_sdk.tools import ParameterType, ToolErrorCode, ToolParameter, ToolResult, ToolSchema

from .system_settings_paths import SettingsPath


class SystemSettingsTool(CapabilityTool):
    """Request one declared application or registered tool setting."""

    def _init_schema(self) -> None:
        """Initialize schema."""
        self.schema = ToolSchema(
            name="system-settings",
            description=(
                "Unified settings tool for application and tool configuration. "
                "Actions: 'list' (discover paths), 'get' (read value), 'set' (update value). "
                "Paths must start with 'app.' or 'tool.<tool_name>.'. Use list to discover valid paths. "
                "Sensitive fields (api_key/secret/token/password) are returned as masked values on 'get' "
                "(with configured status) and can be updated via 'set'."
            ),
            category="system",
            version="3.0.0",
            author="Magi Team",
            parameters=[
                ToolParameter(
                    name="action",
                    type=ParameterType.STRING,
                    description="Action: 'list', 'get', or 'set'",
                    required=True,
                    enum=["list", "get", "set"],
                ),
                ToolParameter(
                    name="path",
                    type=ParameterType.STRING,
                    description="Path to read/update (e.g., 'app.llm.timeout', 'tool.web-search.providers.brave.api_key')",
                    required=False,
                ),
                ToolParameter(
                    name="value",
                    type=ParameterType.STRING,
                    description="Value to set (for 'set' action)",
                    required=False,
                ),
            ],
            examples=[
                {
                    "input": {"action": "list"},
                    "output": "Shows available app.* and tool.* configuration paths",
                },
                {
                    "input": {"action": "set", "path": "app.llm.timeout", "value": "60"},
                    "output": "Updates global app config and persists to runtime config file",
                },
                {
                    "input": {
                        "action": "set",
                        "path": "tool.web-search.providers.brave.api_key",
                        "value": "your-key",
                    },
                    "output": "Routes update to web-search tool config logic",
                },
                {
                    "input": {"action": "get", "path": "app.llm.timeout"},
                    "output": "Returns the configured model timeout",
                },
            ],
            timeout=10,
            dangerous=False,
            effect_class="local_write",
            effect_replay_policy="reconcilable",
            tags=["system", "config", "settings"],
            metadata={
                "read_only_actions": ["list", "get"],
                "task_intents": ["inspect_config", "apply_change", "inspect_runtime_state"],
                "domains": ["config", "runtime"],
                "operations": ["inspect", "edit"],
                "query_shapes": ["config_path", "setting_value"],
                "tool_hint": "Use to inspect or update Magi runtime and tool configuration; prefer source files when the question is about code behavior rather than live config.",
            },
        )

    async def perform(self, parameters: dict[str, Any], context: CapabilityContext) -> ToolResult:
        action = parameters["action"]
        required = {"action"}
        if action != "list":
            required.add("path")
            try:
                SettingsPath.parse(parameters.get("path"))
            except ValueError as exc:
                return ToolResult(success=False, error=str(exc), error_code=ToolErrorCode.INVALID_PATH.value)
        if action == "set":
            required.add("value")
        if parameters.keys() != required:
            return ToolResult(
                success=False, error="Supply exactly the declared fields for this settings action.",
                error_code=ToolErrorCode.INVALID_PARAMETERS.value,
            )
        manage = context.services.manage_setting
        if manage is None:
            return ToolResult(
                success=False, error="Settings are unavailable in this context.",
                error_code=ToolErrorCode.PERMISSION_DENIED.value,
            )
        return await manage()
