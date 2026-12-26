"""Ephemeral local cues for choosing a persona's thoughts in ordinary chat."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from ..memory.l0.contracts import AttentionExchange
from ..memory.l0.working.projection import AttentionQuery

# Discourse markers, generic quantifiers and speech verbs do not identify an episode.
_GENERIC = frozenset((
    "个人 一点 今天 那天 这个 那个 一会儿 已经 觉得 一下 不是 如果 就是 可以 还是 以后 "
    "自己 这样 那样 是不是 这次 其实 大家 一直 后来 之前 说话 时候 要是 怎么 只是 感觉 "
    "那块 这块 聊到 那儿 这儿 出来 我俩 只要 怎么办 一会 会儿 那边 居然 我们 刚才 一起 真的 没有 问他 事情 最近 起来 当时 现在 终于 有点 比较 还有 知道 一点儿 "
    "the about could would should with from just like some want feel know think something "
    "when where have there then that into again they said because before after"
).split())
# Preserve short referents when segmentation splits off their single-character noun.
_POINTED = re.compile(r"[这那][本辆张扇块所把件只家封首双台条间支位][\u4e00-\u9fff]")
_SHIFT = re.compile(
    r"^(?:换个话题|说点别的|对了[，,]|另外[，,]|话说回来|顺便说|by the way\b|unrelated\b|anyway\b)",
    re.I,
)
_FOLLOW_UP = re.compile(
    r"^(?:[他她它]|那[个把件次天些块]|这[个把件次些块]|后来|结果|可是|接着|可我|然后|其实|所以|"
    r"我(?:问|说|跟|给|把|和|觉得|以为|想|看)[他她它那这]|(?:he|she|it|they|then|that|this|but)\b)"
    r"|[把给跟问等让和替][他她它]|[他她它](?:是不是|又|还|就|说|也)|\b(?:him|her|it|them)\b",
    re.I,
)


def content_terms(terms: set[str]) -> frozenset[str]:
    """Keep substantive tokens without counting nested search cuts as independent."""
    usable = {term for term in terms - _GENERIC if len(term) > 1 and not term.isnumeric()}
    return frozenset(t for t in usable if not any(t != s and t in s for s in usable))


def _local_terms(text: str, segmented: set[str]) -> frozenset[str]:
    """Retain names split into individual characters and words outside L0's scripts."""
    bounded = text[:1024]
    supplemental = set(_POINTED.findall(bounded))
    supplemental.update(
        a + b for a, b in zip(bounded, bounded[1:], strict=False)
        if a in segmented and b in segmented
    )
    # Attention uses long Latin words and CJK. Keep short identifiers and
    # other scripts eligible for local lexical and semantic comparisons.
    for word in re.findall(r"[^\W\d_\u3400-\u9fff\u3040-\u30ff]{2,}", bounded):
        if not word.isascii() or (len(word) == 2 and word.isupper()):
            supplemental.add(word.casefold())
    return content_terms(segmented | supplemental)


def partial_pairs(text: str) -> set[str]:
    """Distinguish complete two-character cues from cuts inside longer words."""
    import jieba  # type: ignore[import-untyped]  # No published type stubs.

    pairs: set[str] = set()
    whole: set[str] = set()
    for segment in re.findall(r"[\u3400-\u9fff]{2,}", text[:1024]):
        tokens = list(jieba.tokenize(segment, mode="search"))
        starts = {start for _, start, _ in tokens}
        ends = {end for _, _, end in tokens}
        for i in range(len(segment) - 1):
            pair = segment[i:i + 2]
            pairs.add(pair)
            if i in starts and i + 2 in ends:
                whole.add(pair)
    return pairs - whole


def terms_for(text: str) -> frozenset[str]:
    return _local_terms(text, AttentionQuery.prepare(text, ()).terms)


@dataclass(frozen=True, slots=True, repr=False)
class ReflectionHints:
    """Bounded references from authorized prompt inputs, never a new search query."""

    exchanges: tuple[AttentionExchange, ...] = ()
    attention: tuple[str, ...] = ()
    associated: tuple[str, ...] = ()

    @classmethod
    def from_turn(
        cls, *, user_id: str, session_id: str, exchanges: tuple[AttentionExchange, ...],
        workbench: list[dict[str, Any]], associated: tuple[str, ...],
    ) -> ReflectionHints:
        attention = []
        for frame in workbench:
            session = frame.get("session") or {}
            if session.get("session_id") != session_id or session.get("user_id") != user_id:
                continue
            for item in frame.get("attention_items", ())[:12]:
                if (item.get("evidence_mode") == "direct" and item.get("status") == "active"
                        and item.get("kind") in {"focus", "situation", "active_object", "open_loop"}
                        and isinstance(item.get("summary"), str)):
                    attention.append(item["summary"][:240])
        return cls(exchanges[:2], tuple(attention[:12]), associated)


@dataclass(frozen=True, slots=True, repr=False)
class ReflectionSituation:
    current: frozenset[str]
    previous: frozenset[str]
    supported: frozenset[str]
    mentioned: frozenset[str]
    fragments: frozenset[str]

    @classmethod
    def prepare(cls, query: str, hints: ReflectionHints) -> ReflectionSituation:
        """Resolve only a local continuation. Replies may discourage repeats, never create anchors."""
        cues = AttentionQuery.prepare(query, hints.exchanges)
        text = query.strip()
        current = _local_terms(text, cues.terms)
        follows = bool(
            current and len(text) <= 80 and not _SHIFT.search(text)
            and _FOLLOW_UP.search(text)
        )
        previous = (
            _local_terms(hints.exchanges[0].user_text, cues.previous_terms)
            if follows and hints.exchanges else frozenset()
        )
        # A selected L0 item or a verified prior user quote can substantiate a
        # subject already in view. Neither is allowed to choose a topic alone.
        support: set[str] = set()
        for source in (*hints.attention, *hints.associated):
            terms = terms_for(source)
            if terms & (current | previous):
                support.update(terms)
        # A two-character cut across a word boundary can explain high vector
        # similarity. Keep it as a collision check only, never a positive cue.
        fragments = frozenset(partial_pairs(text) - _GENERIC - current)
        return cls(current, previous, frozenset(support), content_terms(cues.mentioned), fragments)
