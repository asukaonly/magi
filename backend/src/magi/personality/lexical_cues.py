"""Substantive words for local persona cue selection."""

from __future__ import annotations

import re
from functools import cached_property

# Discourse markers, generic quantifiers and speech verbs do not identify a topic.
GENERIC_TERMS = frozenset((
    "个人 一点 今天 那天 这个 那个 一会儿 已经 觉得 一下 不是 如果 就是 可以 还是 以后 "
    "自己 这样 那样 是不是 这次 其实 大家 一直 后来 之前 说话 时候 要是 怎么 只是 感觉 "
    "那块 这块 聊到 那儿 这儿 出来 我俩 只要 怎么办 一会 会儿 那边 居然 我们 刚才 一起 真的 没有 问他 事情 最近 起来 当时 现在 终于 有点 比较 还有 知道 一点儿 "
    "the about could would should with from just like some want feel know think something "
    "when where have there then that into again they said because before after"
).split())


def content_terms(terms: set[str]) -> frozenset[str]:
    """Keep substantive tokens without counting nested search cuts as independent."""
    usable = {term for term in terms - GENERIC_TERMS if len(term) > 1 and not term.isnumeric()}
    return frozenset(t for t in usable if not any(t != s and t in s for s in usable))


def _shift_terms(text: str) -> frozenset[str]:
    """Keep whole words so overlapping character fragments cannot vote twice."""
    bounded = text[:1024].casefold()
    words = set(re.findall(r"[a-z0-9_]{3,}", bounded))
    for segment in re.findall(r"[\u3400-\u9fff]{2,}", bounded):
        import jieba  # type: ignore[import-untyped]  # No published type stubs.

        words.update(jieba.cut(segment, HMM=False))
    return content_terms(words)


class ShiftCues:
    """Lazy lexical support, scoped to a single turn without retaining chat data."""

    def __init__(self, message: str, attention: list[str]) -> None:
        self._message = message[:1024]
        self._attention = attention

    @cached_property
    def _pairs(self) -> set[str]:
        text = self._message.casefold()
        return {text[i:i + 2] for i in range(len(text) - 1)}

    @cached_property
    def _terms(self) -> frozenset[str]:
        return _shift_terms(self._message)

    @cached_property
    def _attention_terms(self) -> frozenset[str]:
        return _shift_terms(" ".join(self._attention))

    def supports(self, condition: str) -> bool:
        """Require independent words, or a whole word reinforced by authored attention."""
        text = condition[:1024].casefold()
        # Avoid loading a segmentation dictionary for disjoint inputs.
        if not any(text[i:i + 2] in self._pairs for i in range(len(text) - 1)):
            return False
        shared = self._terms & _shift_terms(text)
        return len(shared) >= 2 or bool(shared and shared & self._attention_terms)
