"""Exact whole-message controls for an active run."""

import re

_CANCEL = frozenset({
    "stop", "cancel", "abort", "never mind", "nevermind", "halt", "quit",
    "stop it", "stop now", "cancel it", "cancel that", "abort it",
    "don't do that", "don’t do that", "dont do that", "do not do that",
    "不用做了", "不用了", "先停", "先停一下", "停一下", "停下", "停止", "取消",
    "别做了", "算了", "算了吧", "不做了",
})


def is_strict_cancel_text(user_text: str) -> bool:
    """Allow repeated controls. Keep quotes, paths and command syntax intact."""
    text = user_text.strip().rstrip(".!。！").casefold()
    return all(" ".join(part.split()) in _CANCEL for part in re.split(r"[.,!;。，！；、\n]+", text))
