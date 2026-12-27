"""Host-owned learning scope on a user's reply to a single assistant bubble."""

from __future__ import annotations

import re
from typing import Literal, get_args

ReplyFeedbackScope = Literal["turn", "relationship", "user"]
REPLY_FEEDBACK_SCOPES = get_args(ReplyFeedbackScope)
REPLY_FEEDBACK_FIELDS = ("reply_feedback_scope", "feedback_target_message_id", "feedback_target_turn_id")
MAX_FEEDBACK_LENGTH = 1600


_LOCAL_EVALUATION = re.compile(
    r"(?:我)?(?:不喜欢|喜欢|讨厌|不爱|受不了|不满意)(?:你)?(?:刚才|刚刚|刚才那|刚刚那|上面|上条|这一?句|那一?句|这条回复|这次回答)|"
    r"(?:你刚才|你刚刚|这条回复|这次回答|上条回复|这一?句|那一?句).{0,24}(?:不喜欢|没接对|太长|太啰嗦|说教|别分析|很烦|没必要|不满意)|"
    r"\b(?:didn['’]t like|disliked?|liked?|hated?|don['’]t like) (?:your (?:last|previous) (?:reply|message|answer)|"
    r"(?:this|that) (?:reply|answer|message)|how you just)\b", re.I,
)
_FUTURE_REQUEST = re.compile(
    r"以后|今后|每次|下次|从现在起|别再|不要再|\b(?:always|never|next time|from now on|in future)\b", re.I,
)


def is_local_reply_critique(text: str) -> bool:
    """Reject local evaluations as implicit evidence of a durable preference.

    This veto cannot authorize a write. A separate explicit future instruction
    still has to pass its owning store's grounding and scope checks.
    """
    return bool(_LOCAL_EVALUATION.search(text) and not _FUTURE_REQUEST.search(text))
