"""Message kinds shared by transcript pagination, display projection and search."""

USER_PAYLOAD_KINDS = ("ask_response", "command_invocation")
ASSISTANT_KINDS = ("assistant_final", "assistant_interim", "assistant_rhythm_segment", "ask_request")
BACKGROUND_STATUS_KINDS = ("background_task_completion", "background_task_pending")
STATUS_KINDS = (
    "command_result",
    "status_note",
    "system_notice",
    "plan_state",
    "permission_request",
    *BACKGROUND_STATUS_KINDS,
)

SEARCHABLE_KINDS = ("user_text", *USER_PAYLOAD_KINDS, *ASSISTANT_KINDS)
DISPLAY_KINDS = (*SEARCHABLE_KINDS, *STATUS_KINDS)
