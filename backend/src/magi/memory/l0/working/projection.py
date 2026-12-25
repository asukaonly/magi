"""Select a read-only, turn-local view of a governed attention frame."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from ..attention import AttentionEvidenceMode, AttentionKind, AttentionStatus
from ..contracts import AttentionExchange

# Discourse and time markers alone do not identify a topic.
_NOISE = frozenset(
    (
        "user and are but for from have how that the their them then there they this was were "
        "what when where which who why with you your today tomorrow yesterday just now also again about "
        "用户 提到 刚才 今天 明天 昨天 最近 现在 之前 然后 一个 这个 那个 自己 我们 他们 你们 "
        "什么 怎么 时候 还是 没有 可能 觉得 其实 已经 一下 有点 那么 还有 可以 这样 那样"
    ).split()
)
_PARTICLES = frozenset(
    "你我他她它这那是也了还很又都就没在和有要会的把吗呢吧啊呀来去从被让想给对可不着得个到里说"
)
_REFERENCE = re.compile(
    r"[它他她]|这个|那个|这样|那样|^(?:然后|其实|可是|所以)|\b(?:it|that|this|they|she|he|then)\b",
    re.I,
)
_CJK = re.compile(r"[\u3400-\u9fff\u3040-\u30ff]+")
_IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9._:/+-]{2,}", re.I)
_Item = dict[str, Any]


def _terms(text: str, *, include_cjk: bool = True) -> set[str]:
    words = {
        word.removesuffix("s") if len(word) > 4 and not word.endswith("ss") else word
        for word in re.findall(r"[a-z0-9]{3,}", text.casefold())
        if word not in _NOISE
    }
    if include_cjk:
        import jieba  # type: ignore[import-untyped]  # No published type stubs.

        for segment in _CJK.findall(text):
            words.update(
                word
                for word in jieba.cut_for_search(segment)
                if word not in _NOISE and word not in _PARTICLES
            )
    return words


def _eligible(item: _Item) -> bool:
    confidence_floor = 0.7 if item["evidence_mode"] == AttentionEvidenceMode.INFERRED else 0.5
    if item["confidence"] < confidence_floor:
        return False
    if item["status"] == AttentionStatus.ACTIVE:
        return bool(item["salience"] >= 0.35)
    return bool(item["status"] == AttentionStatus.BACKGROUND and item["salience"] >= 0.15)


@dataclass(frozen=True, slots=True, repr=False)
class AttentionQuery:
    """Only the current query can retrieve an item from background."""

    terms: set[str]
    identifiers: set[str]
    continuation: bool
    previous_id: str | None
    previous_terms: set[str]
    mentioned: set[str]

    @classmethod
    def prepare(cls, text: str, exchanges: tuple[AttentionExchange, ...]) -> AttentionQuery:
        """Derive bounded lexical cues. Exchanges are newest first."""
        text = text.strip()[:1024]
        terms = _terms(text)
        return cls(
            terms=terms,
            identifiers={word.rstrip(".:") for word in _IDENTIFIER.findall(text.casefold())},
            continuation=not terms or (len(text) <= 80 and bool(_REFERENCE.search(text))),
            previous_id=exchanges[0].turn_id if exchanges else None,
            previous_terms=_terms(exchanges[0].user_text) if exchanges else set(),
            mentioned={
                term for turn in exchanges[:2] for term in _terms(turn.reply_text) if len(term) > 1
            },
        )


def select_attention(
    items: list[_Item],
    *,
    query: AttentionQuery | None,
    last_processed_turn_id: str | None,
) -> list[_Item]:
    """Rank current matches first. Carry at most one implicit referent across a pause."""
    active = AttentionStatus.ACTIVE.value
    background = AttentionStatus.BACKGROUND.value
    eligible = [item for item in items if _eligible(item)]
    if query is None:
        return [item for item in eligible if item["status"] == active][:12]

    constraints: list[_Item] = []
    matches: list[tuple[set[str], _Item, bool]] = []
    weak: list[_Item] = []
    carry: list[_Item] = []
    previous = query.previous_id or last_processed_turn_id
    include_cjk = any(
        not term.isascii() for term in query.terms | query.previous_terms | query.mentioned
    )
    for item in eligible:
        is_active = item["status"] == active
        if is_active and item["kind"] == AttentionKind.CONSTRAINT:
            constraints.append(item)
            continue
        identifiers = {
            str(item[key]).casefold() for key in ("entity_id", "task_id") if item.get(key)
        }
        # Treat opaque keys atomically. A shared prefix like "task" cannot
        # reopen every task-linked loop.
        terms = _terms(item["summary"], include_cjk=include_cjk)
        shared = terms & query.terms
        anchors = {term for term in shared if len(term) > 1}
        anchors.update(identifiers & (query.identifiers | query.terms))
        if anchors:
            matches.append((anchors, item, bool(terms & query.mentioned)))
            continue
        if not is_active or terms & query.mentioned:
            continue
        if shared:
            # A lone, independently segmented CJK token is only a weak anchor.
            weak.append(item)
        elif query.continuation and (
            previous in item["source_turn_ids"]
            or any(len(term) > 1 for term in terms & query.previous_terms)
        ):
            carry.append(item)

    # Keep the workbench salience/recency order on ties. A weak cue must never
    # promote stored background or grant active authority to an inferred link.
    matches.sort(key=lambda pair: len(pair[0]), reverse=True)
    # A narrower match already covers the same shared topic. Keep independent
    # matches so a single message can still intentionally reopen two threads.
    selected = [
        item
        for anchors, item, mentioned in matches
        if not mentioned or not any(anchors < other for other, _, _ in matches)
    ]
    if not selected and (weak or carry):
        selected = [dict((weak or carry)[0], status=background)]
    return (constraints + selected)[:12]
