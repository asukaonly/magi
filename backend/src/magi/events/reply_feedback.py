"""Host-owned learning scope on a user's reply to a single assistant bubble."""

from __future__ import annotations

import re
from typing import Literal, get_args

ReplyFeedbackScope = Literal["turn", "relationship", "user"]
REPLY_FEEDBACK_SCOPES = get_args(ReplyFeedbackScope)
REPLY_FEEDBACK_FIELDS = ("reply_feedback_scope", "feedback_target_message_id", "feedback_target_turn_id")
MAX_FEEDBACK_LENGTH = 1600


_REPLY_REFERENCE = (
    r"(?:(?:你(?:刚刚|刚才|上次)?(?:说|回|答)的?)?(?:(?:这|那|上)一?句(?:话)?|"
    r"(?:这|那|上)(?:一?[条次段个])?(?:的)?(?:回复|回答|回应|解释|建议))|"
    r"你(?:刚才|刚刚)(?:的)?(?:回复|回答|回应|说的话|说话的方式|回得|答得))"
)
_LOCAL_EVALUATION = re.compile(
    r"(?:不喜欢|喜欢|讨厌|不爱|受不了|不满意)(?:你)?(?:刚才|刚刚|上面)?(?:的)?" + _REPLY_REFERENCE + "|"
    + _REPLY_REFERENCE + r".{0,24}(?:不喜欢|没接对|太长|太啰嗦|说教|别分析|很烦|没必要|不满意|太多了)|"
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
