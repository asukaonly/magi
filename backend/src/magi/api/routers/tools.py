"""
Tool Management API Router

Provides tool listing, details, testing and other functions
"""
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any, Literal
import logging

from ... import i18n as core_i18n
from ...plugins.provider import resolve_plugin_manager
from ..services.revisions import require_snapshot_revision, snapshot_revision

logger = logging.getLogger(__name__)

tools_router = APIRouter()


def _ensure_plugins_loaded() -> None:
    try:
        resolve_plugin_manager()
    except RuntimeError:
        logger.debug("Plugin manager not initialized; falling back to currently registered tools")


class ToolProviderInfo(BaseModel):
    """Provider information for multi-provider tools"""
    name: str = Field(..., description="Provider identifier")
    display_name: str = Field(..., description="Human-readable provider name")
    is_ready: bool = Field(..., description="Whether provider is configured and ready")
    required_config: List[str] = Field(default_factory=list, description="Required config paths")


class ToolConfigSpecResponse(BaseModel):
    """Tool config spec for API response"""
    path: str = Field(..., description="Config path (relative to tool namespace)")
    type: Literal["string", "integer", "float", "boolean", "array", "object"] = Field(
        default="string", description="Config value type"
    )
    description: str = Field(default="", description="Config item description")
    sensitive: bool = Field(default=False, description="Can be set but not read")
    read_only: bool = Field(default=False, description="Cannot be changed")
    required: bool = Field(default=False, description="Whether this config is required")
    default: Optional[Any] = Field(default=None, description="Default value")
    enum: Optional[List[Any]] = Field(default=None, description="Enum values for selection")
    placeholder: Optional[str] = Field(default=None, description="Input placeholder hint")
    is_template: bool = Field(default=False, description="Whether this is a template path (e.g., providers.{provider}.api_key)")
    providers: Optional[List[str]] = Field(default=None, description="Providers that this spec applies to")


class ToolConfigResponse(BaseModel):
    """Tool configuration response"""
    name: str = Field(..., description="Tool name")
    revision: str = Field(..., pattern=r"^[a-f0-9]{64}$", description="Opaque settings snapshot revision")
    configurable: bool = Field(..., description="Whether the center persists independent settings for this tool")
    display_name: str = Field(..., description="Human-readable tool name")
    description: str = Field(..., description="Tool description")
    category: str = Field(..., description="Tool category")
    version: str = Field(default="1.0.0", description="Tool version")
    enabled: bool = Field(default=True, description="Whether tool is enabled")
    is_ready: bool = Field(default=True, description="Whether tool is configured and ready")
    is_multi_provider: bool = Field(default=False, description="Whether this is a multi-provider tool")
    providers: List[ToolProviderInfo] = Field(default_factory=list, description="Available providers")
    config_specs: List[ToolConfigSpecResponse] = Field(default_factory=list, description="Config specifications")
    current_values: Dict[str, Any] = Field(default_factory=dict, description="Current config values (non-sensitive)")


class ToolsListResponse(BaseModel):
    """Tools list response with config info"""
    tools: List[ToolConfigResponse] = Field(..., description="List of tools with config info")
    total: int = Field(..., description="Total number of tools")


class ToolConfigUpdateRequest(BaseModel):
    """Tool config update request."""

    updates: Dict[str, Any] = Field(..., description="Config updates (path -> value)")
    enabled: Optional[bool] = Field(default=None, description="Update enabled status")
    revision: str | None = None


# ============ Tool Config Endpoints ============

def _get_tool_display_name(tool_name: str) -> str:
    """Convert tool name to display name"""
    name_map = {
        "web-search": "Web Search",
        "weather": "Weather",
        "web-fetch": "Web Fetch",
        "bash": "Bash",
        "powershell": "PowerShell",
        "file-read": "File Read",
        "file-write": "File Write",
        "file-list": "File List",
        "capabilities": "Capabilities",
        "skills-creator": "Skills Creator",
        "system-settings": "System Settings",
    }
    return name_map.get(tool_name, tool_name.replace("-", " ").title())


def _resolve_tool_instance(tool_name: str):
    from ...tools.registry import tool_registry
    from ...tools.builtin.catalog import CORE_TOOL_CLASSES

    tool = tool_registry.get_tool(tool_name)
    if tool is not None:
        return tool

    for tool_class in CORE_TOOL_CLASSES:
        instance = tool_class()
        schema = instance.get_schema()
        if schema and schema.name == tool_name:
            return instance
    return None


def _is_multi_provider_tool(tool) -> bool:
    """Check if tool is a multi-provider tool"""
    from ...tools.schema import MultiProviderTool
    return isinstance(tool, MultiProviderTool)


def _get_provider_display_name(provider_name: str) -> str:
    """Convert provider name to display name"""
    name_map = {
        "duckduckgo": "DuckDuckGo",
        "brave": "Brave Search",
        "perplexity": "Perplexity AI",
        "searxng": "SearXNG",
        "tavily": "Tavily",
        "openmeteo": "Open-Meteo",
        "qweather": "QWeather",
    }
    return name_map.get(provider_name, provider_name.replace("-", " ").title())


def _tool_config_revision(tool_name: str, config: Any) -> str:
    settings = getattr(config.tools, tool_name.replace("-", "_"), None)
    return snapshot_revision({"name": tool_name, "settings": settings.model_dump(mode="json") if isinstance(settings, BaseModel) else None})


def _build_tool_config_response(tool_name: str, tool) -> ToolConfigResponse:
    """Build ToolConfigResponse from a tool instance"""
    schema = tool.get_schema()
    from ...tools.tool_settings import published_specs

    config_specs_raw = published_specs(tool)

    # Convert config specs to response format
    config_specs = []
    for spec in config_specs_raw:
        is_template = "{provider}" in spec.path
        config_specs.append(ToolConfigSpecResponse(
            path=spec.path,
            type=spec.type,
            description=spec.description,
            sensitive=spec.sensitive,
            read_only=spec.read_only,
            required=getattr(spec, 'required', False),
            default=getattr(spec, 'default', None),
            enum=getattr(spec, 'enum', None),
            placeholder=getattr(spec, 'placeholder', None),
            is_template=is_template,
            providers=getattr(spec, 'providers', None),
        ))

    # Build providers info for multi-provider tools
    providers = []
    is_multi_provider = _is_multi_provider_tool(tool)
    if is_multi_provider:
        all_providers = tool.get_all_provider_names()
        available_providers = tool.get_available_providers()
        for provider_name in all_providers:
            required_config = _required_provider_paths(config_specs_raw, provider_name)
            providers.append(ToolProviderInfo(
                name=provider_name,
                display_name=_get_provider_display_name(provider_name),
                is_ready=provider_name in available_providers,
                required_config=required_config,
            ))

    # Get current values (non-sensitive)
    current_values = {}
    from ...config import get_config
    config = get_config()

    from ...tools.availability import tool_enabled
    from ...tools.catalog_context import tool_ready

    if tool_name == "weather":
        current_values["default_provider"] = config.tools.weather.default_provider
        current_values.update(_provider_current_values(config.tools.weather.providers, config_specs_raw))
    elif tool_name == "web-search":
        current_values["default_provider"] = config.tools.web_search.default_provider
        current_values.update(_provider_current_values(config.tools.web_search.providers, config_specs_raw))
    elif tool_name == "web-fetch":
        current_values.update({
            "allow_rfc2544_benchmark_range": config.tools.web_fetch.allow_rfc2544_benchmark_range,
            "allow_private_network": config.tools.web_fetch.allow_private_network,
            "private_network_allowlist": list(config.tools.web_fetch.private_network_allowlist),
        })

    return ToolConfigResponse(
        name=tool_name,
        configurable=isinstance(getattr(config.tools, tool_name.replace("-", "_"), None), BaseModel),
        revision=_tool_config_revision(tool_name, config),
        display_name=_get_tool_display_name(tool_name),
        description=schema.description if schema else "",
        category=schema.category if schema else "general",
        version=schema.version if schema else "1.0.0",
        enabled=tool_enabled(tool_name, config=config),
        is_ready=tool_ready(tool),
        is_multi_provider=is_multi_provider,
        providers=providers,
        config_specs=config_specs,
        current_values=current_values,
    )


def _required_provider_paths(config_specs_raw: list[Any], provider_name: str) -> list[str]:
    required_paths: list[str] = []

    for spec in config_specs_raw:
        if not getattr(spec, "required", False):
            continue

        supported_providers = getattr(spec, "providers", None)
        if supported_providers and provider_name not in supported_providers:
            continue

        path = str(spec.path)
        if "{provider}" in path:
            required_paths.append(path.replace("{provider}", provider_name))
        elif f"providers.{provider_name}." in path:
            required_paths.append(path)

    return required_paths


def _provider_current_values(
    provider_configs: dict[str, Any],
    config_specs_raw: list[Any],
) -> dict[str, Any]:
    values: dict[str, Any] = {}

    for spec in config_specs_raw:
        path = str(spec.path)
        if getattr(spec, "sensitive", False):
            continue
        supported_providers = getattr(spec, "providers", None) or list(provider_configs.keys())
        if path == "default_provider":
            continue
        if "{provider}" not in path:
            continue

        field_name = path.split(".")[-1]
        for provider_name in supported_providers:
            config = provider_configs.get(provider_name)
            if config is None or not hasattr(config, field_name):
                continue
            values[path.replace("{provider}", provider_name)] = getattr(config, field_name)

    return values


@tools_router.get("/config", response_model=ToolsListResponse)
async def list_tools_with_config():
    """
    Get all tools with their configuration information.

    Returns:
        List of tools with config specs and current values
    """
    from ...tools.registry import tool_registry
    from ...tools.builtin.catalog import CORE_TOOL_CLASSES
    _ensure_plugins_loaded()

    tools_response = []
    tool_names = set(tool_registry.list_tools())
    for tool_class in CORE_TOOL_CLASSES:
        schema = tool_class().get_schema()
        if schema is not None:
            tool_names.add(schema.name)

    for tool_name in sorted(tool_names):
        tool = _resolve_tool_instance(tool_name)
        if tool:
            tools_response.append(_build_tool_config_response(tool_name, tool))

    return ToolsListResponse(
        tools=tools_response,
        total=len(tools_response),
    )


@tools_router.get("/{tool_name}/config", response_model=ToolConfigResponse)
async def get_tool_config(tool_name: str):
    """
    Get configuration information for a specific tool.

    Args:
        tool_name: Tool name

    Returns:
        Tool config details
    """
    _ensure_plugins_loaded()

    tool = _resolve_tool_instance(tool_name)
    if not tool:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=core_i18n.t(
                "tools.errors.not_found",
                fallback="Tool {tool_name} not found",
                tool_name=tool_name,
            ),
        )

    return _build_tool_config_response(tool_name, tool)


@tools_router.put("/{tool_name}/config", response_model=ToolConfigResponse)
async def update_tool_config(tool_name: str, request: ToolConfigUpdateRequest):
    """
    Update tool configuration.

    Args:
        tool_name: Tool name
        request: Config update request

    Returns:
        Update result
    """
    from ...config import get_config, save_config, reload_config
    from ...config.loader import config_write_guard
    _ensure_plugins_loaded()

    tool = _resolve_tool_instance(tool_name)
    if not tool:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=core_i18n.t(
                "tools.errors.not_found",
                fallback="Tool {tool_name} not found",
                tool_name=tool_name,
            ),
        )

    from ...tools.tool_settings import tool_updates

    try:
        updates = tool_updates(tool, request.updates)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid or unsupported tool setting") from exc

    config_updates = {}
    for path, value in updates.items():
        full_path = f"tools.{tool_name.replace('-', '_')}.{path}"
        config_updates[full_path] = value

    # Handle enabled status
    if request.enabled is not None:
        full_path = f"tools.{tool_name.replace('-', '_')}.enabled"
        config_updates[full_path] = request.enabled

    with config_write_guard():
        current = get_config()
        require_snapshot_revision(request.revision, _tool_config_revision(tool_name, current))
        if not config_updates:
            return _build_tool_config_response(tool_name, tool)
        if not isinstance(getattr(current.tools, tool_name.replace("-", "_"), None), BaseModel):
            raise HTTPException(status_code=422, detail="This tool has no center-owned configuration")
        if save_config(config_updates):
            reload_config()
            logger.info("Tool %s config updated: %s", tool_name, list(request.updates.keys()))
            return _build_tool_config_response(tool_name, tool)

    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=core_i18n.t("tools.config.save_failed", fallback="Failed to save configuration"),
    )
