"""Host-owned learning scope on a user's reply to a single assistant bubble."""

from __future__ import annotations

from typing import Literal, get_args

ReplyFeedbackScope = Literal["turn", "relationship", "user"]
REPLY_FEEDBACK_SCOPES = get_args(ReplyFeedbackScope)
REPLY_FEEDBACK_FIELDS = ("reply_feedback_scope", "feedback_target_message_id", "feedback_target_turn_id")
MAX_FEEDBACK_LENGTH = 1600
