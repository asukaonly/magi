"""Tool authoring contracts for Magi plugins.

This module intentionally contains only lightweight, host-agnostic tool
contracts and helper logic. Runtime registries, planners, built-in tools,
and provider implementations remain backend-owned.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from copy import deepcopy
from enum import Enum
from typing import Annotated, Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, JsonValue, WithJsonSchema, model_validator

from .runtime import InvocationIdentity, OperationResult, PluginConnection, ResourceRef
from .host_services import HostServices


class ParameterType(str, Enum):
    """Tool parameter type enum."""

    STRING = "string"
    INTEGER = "integer"
    FLOAT = "float"
    BOOLEAN = "boolean"
    ARRAY = "array"
    OBJECT = "object"
    FILE = "file"


class ToolErrorCode(str, Enum):
    """Standardized tool error codes."""

    PERMISSION_DENIED = "PERMISSION_DENIED"
    ACCESS_DENIED = "ACCESS_DENIED"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    ROLE_NOT_ALLOWED = "ROLE_NOT_ALLOWED"
    INVALID_PARAMETERS = "INVALID_PARAMETERS"
    FILE_READ_REQUIRED = "FILE_READ_REQUIRED"
    INVALID_CONFIG = "INVALID_CONFIG"
    INVALID_PROVIDER = "INVALID_PROVIDER"
    INVALID_PATH = "INVALID_PATH"
    INVALID_URL = "INVALID_URL"
    INVALID_ACTION = "INVALID_ACTION"
    INVALID_MODE = "INVALID_MODE"
    INVALID_DAYS = "INVALID_DAYS"
    INVALID_NAME = "INVALID_NAME"
    MISSING_PATH = "MISSING_PATH"
    MISSING_VALUE = "MISSING_VALUE"
    MISSING_LOCATION = "MISSING_LOCATION"
    MISSING_QUERY = "MISSING_QUERY"
    EXECUTION_ERROR = "EXECUTION_ERROR"
    TIMEOUT = "TIMEOUT"
    RATE_LIMITED = "RATE_LIMITED"
    POLICY_BLOCKED = "POLICY_BLOCKED"
    NOT_IMPLEMENTED = "NOT_IMPLEMENTED"
    UNSUPPORTED = "UNSUPPORTED"
    UNSUPPORTED_PATH = "UNSUPPORTED_PATH"
    READ_ONLY = "READ_ONLY"
    TYPE_ERROR = "TYPE_ERROR"
    TOOL_NOT_FOUND = "TOOL_NOT_FOUND"
    PROVIDER_ERROR = "PROVIDER_ERROR"
    PROVIDER_NOT_CONFIGURED = "PROVIDER_NOT_CONFIGURED"
    PROVIDER_CHALLENGE = "PROVIDER_CHALLENGE"
    NO_PROVIDERS_CONFIGURED = "NO_PROVIDERS_CONFIGURED"
    ALL_PROVIDERS_FAILED = "ALL_PROVIDERS_FAILED"
    CANCELLED = "CANCELLED"
    FILE_NOT_FOUND = "FILE_NOT_FOUND"
    PATH_NOT_FOUND = "PATH_NOT_FOUND"
    NOT_A_FILE = "NOT_A_FILE"
    NOT_A_DIRECTORY = "NOT_A_DIRECTORY"
    IS_DIRECTORY = "IS_DIRECTORY"
    DIRECTORY_NOT_FOUND = "DIRECTORY_NOT_FOUND"
    OFFSET_OUT_OF_RANGE = "OFFSET_OUT_OF_RANGE"
    READ_ERROR = "READ_ERROR"
    WRITE_ERROR = "WRITE_ERROR"
    DECODE_ERROR = "DECODE_ERROR"
    LIST_ERROR = "LIST_ERROR"
    SAVE_FAILED = "SAVE_FAILED"
    DIR_CREATE_ERROR = "DIR_CREATE_ERROR"
    COMMAND_FAILED = "COMMAND_FAILED"
    FETCH_FAILED = "FETCH_FAILED"
    QWEATHER_BASE_URL_REQUIRED = "QWEATHER_BASE_URL_REQUIRED"


class ToolParameter(BaseModel):
    """Tool parameter definition."""

    name: str = Field(..., description="Parameter name")
    type: ParameterType = Field(..., description="Parameter type")
    description: str = Field(..., description="Parameter description")
    required: bool = Field(default=False, description="Whether required")
    default: Any = Field(default=None, description="Default value")
    enum: Optional[List[Any]] = Field(default=None, description="Enum values")
    min_value: Optional[float] = Field(default=None, description="Minimum value (numeric)")
    max_value: Optional[float] = Field(default=None, description="Maximum value (numeric)")
    array_item_type: Optional[ParameterType] = Field(
        default=None,
        description="Array item type when parameter type is array",
    )


def _output_schema() -> dict[str, JsonValue]:
    return {"type": ["object", "array", "string", "number", "boolean", "null"]}


class ToolSchema(BaseModel):
    """Tool schema."""

    name: str = Field(..., description="Tool name")
    description: str = Field(..., description="Tool description")
    category: str = Field(..., description="Tool category")
    version: str = Field(default="1.0.0", description="Tool version")
    author: str = Field(default="Magi Team", description="Author")
    parameters: List[ToolParameter] = Field(
        default_factory=list, description="Parameter list"
    )
    input_schema: dict[str, JsonValue] | None = None
    output_schema: dict[str, JsonValue] = Field(
        default_factory=_output_schema
    )
    examples: List[Dict[str, Any]] = Field(
        default_factory=list, description="Usage examples"
    )
    timeout: float = Field(default=30.0, gt=0, allow_inf_nan=False, description="Execution ceiling in seconds")
    requires_auth: bool = Field(
        default=False, description="Whether authentication required"
    )
    allowed_roles: List[str] = Field(default_factory=list, description="Allowed roles")
    dangerous: bool = Field(default=False, description="Whether dangerous operation")
    effect_class: Literal[
        "read_only",
        "local_write",
        "external_write",
        "destructive",
        "unknown",
    ] = Field(
        default="unknown",
        description=(
            "The class of state changed by a successful invocation. Unknown is "
            "fail-closed for capability reuse and automatic completion."
        ),
    )
    effect_replay_policy: Literal[
        "read_only",
        "idempotent",
        "idempotent_with_key",
        "non_idempotent",
        "reconcilable",
        "unknown",
    ] = Field(
        default="unknown",
        description=(
            "Crash-replay safety for external effects. Unknown is fail-closed "
            "when an earlier attempt has an ambiguous outcome."
        ),
    )
    effect_idempotency_key_parameter: Optional[str] = Field(
        default=None,
        description=(
            "Argument carrying the provider idempotency key when "
            "effect_replay_policy is idempotent_with_key."
        ),
    )
    feature_flags: List[str] = Field(
        default_factory=list, description="Required feature flags"
    )
    tags: List[str] = Field(default_factory=list, description="Tags")
    metadata: Dict[str, Any] = Field(default_factory=dict, description="Other metadata")

    @model_validator(mode="after")
    def _require_read_effect(self) -> ToolSchema:
        if self.effect_replay_policy == "read_only" and self.effect_class != "read_only":
            raise ValueError("Read-only replay requires an explicit read-only effect")
        return self

    def json_input_schema(self) -> dict[str, JsonValue]:
        """Return the complete JSON Schema consumed by invocation and model APIs."""
        if self.input_schema is not None:
            return deepcopy(self.input_schema)
        properties: dict[str, JsonValue] = {}
        required: list[JsonValue] = []
        types = {"float": "number", "file": "string"}
        for parameter in self.parameters:
            prop: dict[str, JsonValue] = {
                "type": types.get(parameter.type.value, parameter.type.value),
                "description": parameter.description,
            }
            if parameter.type == ParameterType.ARRAY:
                item_type = parameter.array_item_type or ParameterType.STRING
                prop["items"] = {"type": types.get(item_type.value, item_type.value)}
            if parameter.enum is not None:
                prop["enum"] = parameter.enum
            if parameter.min_value is not None:
                prop["minimum"] = parameter.min_value
            if parameter.max_value is not None:
                prop["maximum"] = parameter.max_value
            if parameter.default is not None:
                prop["default"] = parameter.default
            properties[parameter.name] = prop
            if parameter.required:
                required.append(parameter.name)
        return {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        }

    def as_info(self) -> dict[str, Any]:
        """Describe one schema snapshot without changing the registered instance."""
        return {
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "parameters": [p.model_dump(mode="json") for p in self.parameters],
            "examples": self.examples,
            "version": self.version,
            "dangerous": self.dangerous,
            "tags": list(self.tags),
            "metadata": dict(self.metadata),
            "input_schema": self.json_input_schema(),
            "output_schema": self.output_schema,
        }


class ToolExecutionContext(BaseModel):
    """Public tool context; the worker binds its invocation-scoped host client."""

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    agent_id: str
    invocation: InvocationIdentity | None = None
    connection: PluginConnection | None = None
    progress: Any = Field(
        default=None, description="Host-bound async progress publisher"
    )
    task_id: Optional[str] = None
    workspace: str = Field(default="./workspace", description="Working directory")
    env_vars: Dict[str, str] = Field(
        default_factory=dict, description="Environment variables"
    )
    permissions: List[str] = Field(default_factory=list, description="Permission list")
    enabled_features: List[str] = Field(
        default_factory=list, description="Enabled feature flags"
    )
    host: Annotated[HostServices | None, WithJsonSchema({"type": "null"})] = Field(
        default=None,
        exclude=True,
        description="Worker-bound typed host client; never serialized",
    )


class ToolResult(BaseModel):
    """Tool execution result."""

    success: bool
    data: Any = None
    model_text: str | None = Field(
        default=None,
        description="Optional plain text or Markdown observation for a successful result; data remains canonical.",
    )
    error: Optional[str] = None
    error_code: Optional[str] = None
    execution_time: float = 0.0
    metadata: Dict[str, Any] = Field(default_factory=dict)
    resources: list[ResourceRef] = Field(default_factory=list)
    operation_status: (
        Literal["succeeded", "failed", "cancelled", "uncertain"] | None
    ) = None

    @classmethod
    def from_operation(cls, result: OperationResult) -> "ToolResult":
        """Preserve uncertain and cancelled outcomes across tool transports."""
        return cls(
            success=result.status == "succeeded",
            data=result.value,
            model_text=result.model_text,
            error=result.message,
            error_code=result.error_code,
            resources=result.resources,
            operation_status=result.status,
        )


class Tool(ABC):
    """Tool base class."""

    def __init__(self) -> None:
        self.schema: Optional[ToolSchema] = None
        self._init_schema()

    @abstractmethod
    def _init_schema(self) -> None:
        """Initialize tool schema."""

    @abstractmethod
    async def execute(
        self,
        parameters: Dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        """Execute the tool."""

    async def validate_parameters(
        self,
        parameters: Dict[str, Any],
    ) -> tuple[bool, Optional[str]]:
        """Validate parameters against the declared schema."""
        for param in self.get_schema().parameters:
            if param.required and param.name not in parameters:
                return False, f"Missing required parameter: {param.name}"

            if param.name in parameters:
                value = parameters[param.name]

                if param.type == ParameterType.STRING:
                    if not isinstance(value, str):
                        return False, f"Parameter {param.name} must be a string"
                elif param.type == ParameterType.INTEGER:
                    if not isinstance(value, int):
                        return False, f"Parameter {param.name} must be an integer"
                elif param.type == ParameterType.FLOAT:
                    if not isinstance(value, (int, float)):
                        return False, f"Parameter {param.name} must be a number"
                elif param.type == ParameterType.BOOLEAN:
                    if not isinstance(value, bool):
                        return False, f"Parameter {param.name} must be a boolean"
                elif param.type == ParameterType.ARRAY:
                    if not isinstance(value, list):
                        return False, f"Parameter {param.name} must be an array"
                elif param.type == ParameterType.OBJECT:
                    if not isinstance(value, dict):
                        return False, f"Parameter {param.name} must be an object"

                if param.enum and value not in param.enum:
                    return False, f"Parameter {param.name} must be one of {param.enum}"

                if param.min_value is not None and isinstance(value, (int, float)):
                    if value < param.min_value:
                        return (
                            False,
                            f"Parameter {param.name} must be >= {param.min_value}",
                        )

                if param.max_value is not None and isinstance(value, (int, float)):
                    if value > param.max_value:
                        return (
                            False,
                            f"Parameter {param.name} must be <= {param.max_value}",
                        )

        return True, None

    async def before_execution(
        self,
        parameters: Dict[str, Any],
        context: ToolExecutionContext,
    ) -> tuple[bool, Optional[str]]:
        """Optional pre-execution hook."""
        return True, None

    async def after_execution(
        self,
        result: ToolResult,
        context: ToolExecutionContext,
    ) -> ToolResult:
        """Optional post-execution hook."""
        return result

    async def clear_user_content(self) -> None:
        """Discard user-derived runtime content retained by this tool.

        Tools that keep prompts, query text, fetched content, results, or other
        user-derived values in memory must override this hook. Configuration,
        credentials, and provider clients should be preserved.
        """
        return None

    def get_schema(self) -> ToolSchema:
        """Get the initialized tool schema."""
        if self.schema is None:
            raise ValueError(f"Tool {type(self).__name__} must define a schema")
        return self.schema

    def get_info(self) -> dict[str, Any]:
        """Describe the registered schema."""
        return self.get_schema().as_info()

    def is_ready(self) -> bool:
        """Check if the tool is ready to use."""
        return True


__all__ = [
    "ParameterType",
    "Tool",
    "ToolErrorCode",
    "ToolExecutionContext",
    "ToolParameter",
    "ToolResult",
    "ToolSchema",
]
