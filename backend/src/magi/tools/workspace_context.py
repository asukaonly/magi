"""Supply only authorized workspace facts to bundled file capabilities."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityServices, CapabilityTool

from magi.core.tool_context import ToolExecutionContext
from magi.core.tool_scope import runs_project_code
from magi.utils.packaged_paths import get_repo_root
from .builtin.file_diff_tool import FileDiffTool
from .builtin.file_edit_tool import FileEditTool
from .builtin.file_info_tool import FileInfoTool
from .builtin.file_list_tool import FileListTool
from .builtin.file_read_tool import FileReadTool
from .builtin.file_rollback_tool import FileRollbackTool
from .builtin.file_write_tool import FileWriteTool
from .builtin.glob_tool import GlobTool
from .builtin.grep_tool import GrepTool
from .builtin.verify_tool import VerifyTool

if TYPE_CHECKING:
    from .invocation_context import InvocationScope

_MUTATIONS = frozenset({FileEditTool, FileRollbackTool, FileWriteTool})
_SESSION_TOOLS = _MUTATIONS | {FileReadTool, FileDiffTool, VerifyTool}
WORKSPACE_TOOLS = _SESSION_TOOLS | {FileListTool, FileInfoTool, GlobTool, GrepTool}


def workspace_context(
    scope: InvocationScope, tool: CapabilityTool, parameters: dict[str, Any], host: ToolExecutionContext,
) -> CapabilityContext:
    """The registry has already consumed any required project approval."""
    kind = type(tool)
    return CapabilityContext(
        agent_id=host.agent_id,
        workspace=host.workspace,
        caller_session_id=host.caller_session_id if kind in _SESSION_TOOLS else "",
        project_approved=kind is VerifyTool and runs_project_code(tool.get_schema().name, parameters),
        ripgrep_directory=str(get_repo_root() / "runtime" / "bin" / "ripgrep") if kind is GrepTool else None,
        services=CapabilityServices(cancelled=scope.observe(host.is_cancelled) if kind in _MUTATIONS else None),
    )
