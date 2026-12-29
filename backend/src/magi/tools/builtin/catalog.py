"""Bundled capability inventory, independent of the runtime control plane."""
from __future__ import annotations

from .ask_user_question_tool import AskUserQuestionTool
from .bash_tool import BashTool
from .shell_job_tool import ShellJobTool
from .capabilities_tool import CapabilitiesTool
from .current_time_tool import CurrentTimeTool
from .environment_query_tool import EnvironmentQueryTool
from .delegate_to_external_coder_tool import DelegateToExternalCoderTool
from .detach_to_background_tool import DetachToBackgroundTool
from .file_diff_tool import FileDiffTool
from .file_edit_tool import FileEditTool
from .file_info_tool import FileInfoTool
from .file_list_tool import FileListTool
from .file_read_tool import FileReadTool
from .file_rollback_tool import FileRollbackTool
from .file_write_tool import FileWriteTool
from .find_relevant_tools_tool import FindRelevantToolsTool
from .glob_tool import GlobTool
from .grep_tool import GrepTool
from .image_generation_tool import ImageGenerationTool
from .memory_query_tool import MemoryQueryTool
from .powershell_tool import PowerShellTool
from .chat_stickers_tool import ChatStickersTool
from .prepare_chat_attachments_tool import PrepareChatAttachmentsTool
from .read_chat_attachment_tool import ReadChatAttachmentTool
from .schedule_tool import ScheduleTool
from .system_settings_tool import SystemSettingsTool
from .trace_query_tool import TraceQueryTool
from .task_query_tool import TaskQueryTool
from .verify_tool import VerifyTool
from .weather_tool import WeatherTool
from .web_fetch_tool import WebFetchTool
from .web_search_tool import WebSearchTool
from ._platform import native_shell_tool_name


def core_tool_classes_for_os(os_name: str | None = None) -> tuple[type, ...]:
    """Return built-in tool classes with exactly one host-native shell."""
    shell_tool = (
        PowerShellTool if native_shell_tool_name(os_name) == "powershell" else BashTool
    )
    return (
        shell_tool,
        ShellJobTool,
        FileReadTool,
        FileWriteTool,
        FileEditTool,
        FileRollbackTool,
        FileDiffTool,
        VerifyTool,
        DelegateToExternalCoderTool,
        FileListTool,
        FileInfoTool,
        GrepTool,
        GlobTool,
        CapabilitiesTool,
        CurrentTimeTool,
        EnvironmentQueryTool,
        FindRelevantToolsTool,
        WebSearchTool,
        WebFetchTool,
        WeatherTool,
        SystemSettingsTool,
        MemoryQueryTool,
        TraceQueryTool,
        TaskQueryTool,
        ScheduleTool,
        ChatStickersTool,
        PrepareChatAttachmentsTool,
        ReadChatAttachmentTool,
        ImageGenerationTool,
        DetachToBackgroundTool,
        AskUserQuestionTool,
    )


CORE_TOOL_CLASSES: tuple[type, ...] = core_tool_classes_for_os()


__all__ = ["CORE_TOOL_CLASSES", "core_tool_classes_for_os"]
