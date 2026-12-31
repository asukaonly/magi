"""Identify a conditional communication preference for candidate selection."""

from __future__ import annotations

import re

# Only a standalone timing preference can be retrieved across topics.
# A compound agreement may carry a separate disclosure restriction.
_WAIT_FOR_REQUEST = re.compile(
    r"(?:(?:(?:以后|今后)?(?:当|每当|如果|在|我|聊|说|提|谈)[^。！？,，;；\n]{1,48},?\s*)?"
    r"(?:先(?:陪我|和我|听我|跟我|让我|听|一起|听听我)[^。！？,，;；\n]{0,20},?\s*)?"
    r"(?:等我(?:主动)?(?:问|开口|要|求助)(?:了|你|的时候|建议|意见)?再|我(?:主动)?问(?:了)?再)"
    r"(?:给(?:我)?(?:点)?(?:建议|意见|方案|办法)|支招|出主意|想办法))"
    r"|(?:(?:when|if|whenever) [^,;.!?\n]{1,70},\s*)?"
    r"(?:(?:listen|let me vent)[^,;.!?\n]{0,22},\s*)?"
    r"(?:wait (?:until|till|for) (?:i|me to) ask (?:before|to) (?:offer(?:ing)?|giv(?:e|ing)) (?:me )?advice"
    r"|(?:only )?(?:offer|give) (?:me )?advice (?:only )?(?:when|if|once|after) i ask)",
    re.I,
)
_OTHER_LIMIT = re.compile(
    r"别(?!人)|不想|不希望|不许|不要|不得|禁止|隐私|保密|不能|不准|不可|"
    r"\b(?:never|don['’]t|do not|private|confidential)\b", re.I,
)


def waits_for_advice_request(text: str) -> bool:
    """Identify a reversible timing choice, independently of its storage category."""
    rule = text.strip().rstrip(".。!！").replace("，", ",")
    return bool(_WAIT_FOR_REQUEST.fullmatch(rule) and not _OTHER_LIMIT.search(rule))
