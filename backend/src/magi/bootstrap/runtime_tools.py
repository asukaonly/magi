"""Host-owned registration of the closed set of runtime tools."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..core.logger import get_logger
from .context import RuntimeBootstrapContext
from .lifecycle import LifecycleModule

if TYPE_CHECKING:
    from ..tools.registry import ToolRegistry

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class RuntimeToolRegistration:
    names: tuple[str, ...]
    close: Callable[[], None]


def register_runtime_tools(registry: ToolRegistry) -> RuntimeToolRegistration:
    """Publish the closed inventory or roll back precisely the registrations we acquired."""
    from ..agent.batch.tools import build_batch_tools
    from ..agent.runtime_tools import AGENT_RUNTIME_TOOL_CLASSES
    from ..control.tools import CONTROL_TOOL_CLASSES
    from ..personal_tasks.tools import PersonalTaskQueryTool, PersonalTaskUpdateTool
    from ..personal_tasks.watch_tools import AttentionWatchQueryTool, AttentionWatchUpdateTool

    instances = (
        *(tool_class() for tool_class in CONTROL_TOOL_CLASSES),
        *(tool_class() for tool_class in AGENT_RUNTIME_TOOL_CLASSES),
        *build_batch_tools(registry),
        PersonalTaskQueryTool(), PersonalTaskUpdateTool(), AttentionWatchQueryTool(), AttentionWatchUpdateTool(),
    )
    registered: list[str] = []
    with ExitStack() as registrations:
        for instance in instances:
            registrations.callback(registry.register(type(instance), tool_instance=instance))
            registered.append(instance.get_schema().name)
        return RuntimeToolRegistration(tuple(registered), registrations.pop_all().close)


class RuntimeFirstPartyToolsModule(LifecycleModule):
    """Register runtime controls independently of capability plugin activation."""

    def __init__(self, context: RuntimeBootstrapContext) -> None:
        super().__init__(
            name="runtime_first_party_tools",
            dependencies=("runtime_plugin_system",),
        )
        self._context = context
        self._registration: RuntimeToolRegistration | None = None

    async def init(self) -> None:
        if self._context.runtime_commands.full_clear_recovery_pending:
            logger.warning("First-party runtime tools held for full-clear recovery")
            return
        from ..tools.registry import tool_registry

        self._registration = register_runtime_tools(tool_registry)
        logger.info("Registered first-party runtime tools", tools=list(self._registration.names))

    async def shutdown(self) -> None:
        if self._registration is not None:
            self._registration.close()
            self._registration = None
