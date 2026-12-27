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

_UNSPECIFIED_FEEDBACK = re.compile(
    r"(?:这样|那样|刚才那句|跟刚才一样|像刚才|照旧|照做|同上|就这|如此|那么做|这么做)|"
    r"\b(?:like that|like this|as before|same as|do that|do this|keep it up)\b", re.I,
)
_ONE_REPLY = re.compile(
    r"(?:这次|本次)(?!聊天|对话)|这回|这一次|这条回复|本条回复|仅此一次|"
    r"\b(?:this time|just (?:this )?once|this reply|this answer only)\b", re.I,
)
_PERSONA_EDIT = re.compile(
    r"(?:修改|调整|重设|重写|更改|改变|换)(?:一下)?(?:你|这个角色|当前人格)的?(?:人格|性格|人设|名字|设定)|"
    r"(?:把|将)(?:你|这个角色|当前人格)的?(?:人格|性格|人设|名字|设定)(?:给我)?(?:改|换|调|重写)|"
    r"\b(?:change|rewrite|edit|replace|reset) your (?:name|persona|personality|character)\b", re.I,
)


def is_single_turn_request(content: str) -> bool:
    """Keep one-reply instructions in the current chat only."""
    return bool(_ONE_REPLY.search(content))


def excludes_durable_feedback(text: str) -> bool:
    """A selected learning scope cannot turn an isolated reaction or a persona edit into a rule."""
    return bool(
        is_single_turn_request(text) or is_local_reply_critique(text)
        or _UNSPECIFIED_FEEDBACK.search(text) or _PERSONA_EDIT.search(text)
    )


def is_local_reply_critique(text: str) -> bool:
    """Reject local evaluations as implicit evidence of a durable preference.

    This veto cannot authorize a write. A separate explicit future instruction
    still has to pass its owning store's grounding and scope checks.
    """
    return bool(_LOCAL_EVALUATION.search(text) and not _FUTURE_REQUEST.search(text))
