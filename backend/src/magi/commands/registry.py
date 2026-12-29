"""Canonical catalog for every user-visible slash command."""

from __future__ import annotations

from typing import Any, Callable, Literal

from magi_plugin_sdk.tools import ToolParameter
from pydantic import BaseModel, ConfigDict

from ..skills.service_access import get_enabled_skill_names
from ..tools.registry import ToolRegistry
from .resolver import UserInvocableResolver, get_default_resolver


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


_BUILTIN_COMMANDS: tuple[CommandDescriptor, ...] = (
    CommandDescriptor(
        name="clear",
        kind="client",
        execution_owner="client",
        description_key="chat.commands.internal.clear",
        dangerous=True,
    ),
    CommandDescriptor(
        name="new-session",
        kind="client",
        execution_owner="client",
        description_key="chat.commands.internal.newSession",
    ),
    CommandDescriptor(
        name="cancel",
        kind="control",
        execution_owner="client",
        description_key="chat.commands.internal.cancel",
    ),
    CommandDescriptor(
        name="help",
        kind="client",
        execution_owner="client",
        description_key="chat.commands.internal.help",
    ),
    CommandDescriptor(
        name="auto",
        kind="control",
        execution_owner="client",
        description_key="chat.reasoning.auto.description",
        reasoning_preference="auto",
    ),
    CommandDescriptor(
        name="fast",
        kind="control",
        execution_owner="client",
        description_key="chat.reasoning.fast.description",
        reasoning_preference="fast",
    ),
    CommandDescriptor(
        name="deep",
        kind="control",
        execution_owner="client",
        description_key="chat.reasoning.deep.description",
        reasoning_preference="deep",
    ),
)


class CommandRegistry:
    """Assemble built-in, tool, and skill commands without duplicate catalogs."""

    def __init__(
        self,
        *,
        tool_registry: ToolRegistry,
        tool_resolver: UserInvocableResolver | None = None,
        skill_indexer_provider: Callable[[], Any] | None = None,
    ) -> None:
        self._tools = tool_registry
        self._tool_resolver = tool_resolver or get_default_resolver()
        self._skill_indexer_provider = skill_indexer_provider

    def list_descriptors(self) -> list[CommandDescriptor]:
        descriptors = [*_BUILTIN_COMMANDS, *self._tool_descriptors(), *self._skill_descriptors()]
        return sorted(descriptors, key=lambda item: (item.name, item.kind))

    def _tool_descriptors(self) -> list[CommandDescriptor]:
        result: list[CommandDescriptor] = []
        for name in self._tool_resolver.list_user_invocable(self._tools):
            info = self._tools.get_tool_info(name) or {}
            result.append(
                CommandDescriptor(
                    name=name,
                    kind="tool",
                    execution_owner="command_runner",
                    description=str(info.get("description") or ""),
                    category=str(info.get("category") or ""),
                    dangerous=bool(info.get("dangerous", False)),
                    parameters=tuple(ToolParameter.model_validate(item) for item in info["parameters"]),
                )
            )
        return result

    def _skill_descriptors(self) -> list[CommandDescriptor]:
        if self._skill_indexer_provider is None:
            return []
        try:
            indexer = self._skill_indexer_provider()
            enabled = set(get_enabled_skill_names())
        except RuntimeError:
            return []
        result: list[CommandDescriptor] = []
        for name in indexer.get_skill_names():
            metadata = indexer.get_metadata(name)
            if (
                metadata is None
                or name not in enabled
                or not metadata.user_invocable
            ):
                continue
            if metadata.context not in (None, "inline", "fork"):
                continue
            context_mode: Literal["inline", "fork"] = "fork" if metadata.context == "fork" else "inline"
            result.append(
                CommandDescriptor(
                    name=metadata.name,
                    kind="skill",
                    execution_owner=(
                        "background_driver" if context_mode == "fork" else "agent_run"
                    ),
                    description=metadata.description or "",
                    category=metadata.category or "",
                    context_mode=context_mode,
                    argument_hint=metadata.argument_hint,
                    tags=tuple(metadata.tags or ()),
                )
            )
        return result


__all__ = ["CommandDescriptor", "CommandRegistry"]
