"""L7 Tools And Skills Layer lifecycle module."""

from __future__ import annotations

from ..bootstrap.lifecycle import LifecycleModule
from ..bootstrap.context import RuntimeBootstrapContext, require_initialized
from ..core.logger import get_logger

logger = get_logger(__name__)


async def clear_session_shell_jobs(user_id: str, session_id: str) -> None:
    """Stop shell processes and forget receipts owned by a deleted conversation."""
    from .registry import tool_registry
    from .builtin._platform import native_shell_tool_name

    from .builtin.bash_tool import BashTool
    from .builtin.powershell_tool import PowerShellTool

    shell = tool_registry.get_tool(native_shell_tool_name())
    if type(shell) is BashTool or type(shell) is PowerShellTool:
        await shell.jobs.close_scope(user_id=user_id, session_id=session_id)


class ToolsModule(LifecycleModule):
    """Configure runtime tool integrations for L7."""

    def __init__(self, context: RuntimeBootstrapContext):
        super().__init__(
            name="runtime_tools",
            dependencies=(
                "runtime_llm",
                "runtime_configuration",
                # The composition root host-registers the `agent` runtime tool
                # (magi.agent.runtime_tools) into the registry. Depend on it so
                # the tool is present before we configure it with the LLM adapter.
                "runtime_first_party_tools",
            ),
        )
        self._context = context

    async def init(self) -> None:
        if self._context.runtime_commands.full_clear_recovery_pending:
            logger.warning("Runtime tool configuration held for full-clear recovery")
            return
        llm_adapter = require_initialized(self._context.llm.llm_adapter, "llm adapter")

        from .registry import tool_registry

        agent_tool = tool_registry.get_tool("agent")
        if agent_tool and hasattr(agent_tool, "configure"):
            agent_tool.configure(llm_adapter=llm_adapter, tool_registry_instance=tool_registry)
            logger.info("Agent tool configured with runtime LLM adapter")

    async def shutdown(self) -> None:
        from .registry import tool_registry
        from .builtin._platform import native_shell_tool_name

        shell = tool_registry.get_tool(native_shell_tool_name())
        if shell is not None:
            await shell.clear_user_content()
