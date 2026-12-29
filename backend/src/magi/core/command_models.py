"""Shared slash command responses and admission conflicts."""

from typing import Literal

from magi_plugin_sdk.tools import ToolParameter
from pydantic import BaseModel, ConfigDict, Field


class CommandConflict(RuntimeError):
    """Submission identity or owner session is unavailable."""


class CommandInProgress(RuntimeError):
    """An accepted command has no durable terminal reply yet."""


class CommandRunResult(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    success: bool
    message_id: str = Field(min_length=1)
    invocation_message_id: str | None = Field(min_length=1)
    output: str
    error: str | None
    error_code: str | None
    execution_time_ms: int = Field(ge=0)


class CommandDescriptor(BaseModel):
    """One slash command and the runtime owner of its execution."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    kind: Literal["client", "control", "tool", "skill"]
    execution_owner: Literal["client", "command_runner", "agent_run", "background_driver"]
    description: str = ""
    description_key: str | None = None
    category: str = ""
    visibility: str = "composer"
    dangerous: bool = False
    parameters: tuple[ToolParameter, ...] = ()
    context_mode: Literal["inline", "fork"] | None = None
    reasoning_preference: Literal["auto", "fast", "deep"] | None = None
    argument_hint: str | None = None
    tags: tuple[str, ...] = ()
