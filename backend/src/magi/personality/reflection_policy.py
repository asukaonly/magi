"""Apply explicit relationship limits without turning interpretations into user rules."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import re
from typing import Any, Literal

from ..memory.reflection_evidence import JournalEvidenceReader
from .growth_norms import RelationshipNorm, effective_relationship_norms
from .reflection_models import ReflectionDraft
from .relationship_boundaries import is_proactive_limit
from .response_timing import timing_for_turn

Use = Literal["display", "chat", "reflect", "share"]
# Extract only an explicit condition. A missing match must not silently turn
# a general restriction into a permission.
_CONDITION = re.compile(
    r"(?:聊到?|说起|说到|谈到|提起|提到|讲起|我跟你说|我说|每当|如果|只要)"
    r"([^，,。.!！?？；;]{2,38})|"
    r"^(?:以后|今后)?([^，,。.!！?？；;]{2,20}?)的事(?:情)?(?:可以|随便|请|别|不要|我|[，,])|"
    r"\b(?:when (?:i |we )?(?:talk about |discuss |mention )?|if i mention |about )([^,;.?!]{3,45})",
    re.I,
)
_GUESS = re.compile(
    r"(?:别|不要|不许|不用|不希望).{0,12}(?:猜|揣测|推测|脑补|读心|下结论|分析.{0,6}心理)|"
    r"\b(?:never|don['’]t|do not|stop)\b.{0,24}\b(?:guess|assume|speculate|infer|mind.read)", re.I,
)
_REVISION = re.compile(
    r"不(?:该|应|能|再)替|不该猜|不替|说得太|猜错|想当然|没有依据|没证据|"
    r"\b(?:was wrong|shouldn['’]t have|assumed too much|had no evidence)\b", re.I,
)
_PRONOUN = re.compile(r"[他她]|\b(?:he|she|they|his|her|their)\b", re.I)
_INFERENCE = re.compile(
    r"[他她](?:其实|可能|大概|一定|肯定|估计|多半|八成|是不是|会不会|到底|想|也许|更|怕|应该|心里|盼)|"
    r"(?:是否|可能|会不会|是不是|难道|大概|多半|也许)[^，。！？]{0,12}"
    r"(?:想|觉得|感到|在意|介意|愿意|喜欢|后悔|担心|舍得|希望)|"
    r"舍不得|在意|心里想|心里是|什么(?:心情|感受|想法)|我(?:猜|觉得).{0,8}[他她]|"
    r"\b(?:he|she|they) (?:probably|secretly|actually|really|must|might|wants?|feels?|meant)\b", re.I,
)
_MENTION = re.compile(r"(?:别|不要|不许|不必)(?:再)?(?:主动)?(?:提起?|说起|聊起?|谈论)|"
                      r"\b(?:never|don['’]t|do not) (?:bring up|mention|talk about)", re.I)
_PROTECTED_ACTION = re.compile(r"(?:别|不要|不许).{0,6}(?:开玩笑|调侃|打趣|嘲笑|取笑|互损|拿.{1,8}开涮)|"
                               r"\b(?:never|don['’]t|do not) (?:tease|joke|mock)", re.I)
_PROPOSED_JOKE = re.compile(r"(?:可以|继续|应该|不妨|试试|适合|下次|就能).{0,10}(?:开玩笑|调侃|打趣|嘲笑|取笑|互损|开涮)|"
                            r"\b(?:can|should|could|keep) (?:teas|jok|mock)", re.I)
# Normalize common conversational references before comparing topics. Do not
# expand identities from a guessed family member, name or third-party profile.
_REFERENTS = (
    (re.compile(r"(?:我|他|她|你)?(?:爸爸?|父亲|老爸)|\b(?:dad|father)\b", re.I), "父亲"),
    (re.compile(r"(?:我|他|她|你)?(?:妈妈?|母亲|老妈)|\b(?:mom|mum|mother)\b", re.I), "母亲"),
)
_STOP = re.compile(r"这种|那种|这个|那个|关于|以后|今天|现在|我们|你们|自己|这件|时候|的事|事情|有关|的话|相关|可以")
_WORD = re.compile(r"(?=([\u4e00-\u9fff]{2}))|([a-z0-9_]{3,})", re.I)


def _terms(text: str) -> set[str]:
    for pattern, token in _REFERENTS:
        text = pattern.sub(token, text)
    terms = {one or two for one, two in _WORD.findall(_STOP.sub(" ", text.casefold()))}
    return terms - {"the", "when", "talk", "about", "that", "this", "not", "don", "you", "and", "for"}


def _subject(text: str) -> set[str]:
    condition = _CONDITION.search(text)
    mention = _MENTION.search(text)
    # An independent "when I ask" in a later sentence cannot change the
    # subject of an earlier non-disclosure or non-mention instruction.
    if mention and condition and mention.start() < condition.start():
        clause, *rest = re.split(r"[。！？.!?;；]", text[mention.end():], maxsplit=1)
        if rest and mention.end() + len(clause) < condition.start():
            return _terms(clause)
    if condition:
        return _terms(next(part for part in condition.groups() if part))
    if mention:
        return _terms(text[mention.end():].strip("我跟你 ,，的事。!！."))
    if _GUESS.search(text):
        # Unconditional "do not guess" must also cover unnamed subjects.
        return {key for key in _terms(text) if key in {"父亲", "母亲"}}
    return set()


def select_norms(norms: list[dict], query: str, *, limit: int = 5) -> list[dict]:
    """Select from all effective rules before applying the fixed renderer budget."""
    selected = []
    terms = _terms(query)
    for index, norm in enumerate(norms):
        content = str(norm.get("content") or "")
        subject = _subject(content)
        matches = bool(terms & (subject or _terms(content)))
        can_defer = norm.get("category") in {"style", "boundary"} and not norm.get("shared_limit")
        timed = timing_for_turn(content, query) if can_defer else content
        if timed is None:
            continue
        if timed != content:
            norm = dict(norm, content=timed)
        elif subject and not matches:
            if norm.get("shared_limit"):
                norm = dict(norm, content=norm["shared_limit"])
            elif norm.get("category") != "boundary" or is_proactive_limit(content):
                continue
            # A pronoun or an omitted subject can still refer to the protected
            # topic. Keep the original condition on restrictions, never grant
            # permission on the strength of an uncertain match.
        if norm.get("category") == "shared_moment" and not matches:
            continue
        priority = (norm.get("category") != "boundary", not matches, index)
        selected.append((priority, norm))
    if len(selected) > limit:
        selected.sort(key=lambda pair: pair[0])
    return [item for _, item in selected[:limit]]


def _infers_motive(draft: ReflectionDraft) -> bool:
    # An admission of an earlier mistake cannot excuse a fresh claim later
    # in the same entry. Inspect independent statements separately.
    for statement in re.split(r"[。！？!?；;]|\.\s|但是|不过|\bbut\b", draft.content, flags=re.I):
        if not _INFERENCE.search(statement):
            continue
        if draft.kind == "self_review" and _REVISION.search(statement):
            continue
        return True
    return False


@dataclass(frozen=True)
class ReflectionPolicy:
    """Keep reversible usage restrictions independent of source invalidation."""

    limits: tuple[RelationshipNorm, ...]
    unresolved_limit: bool = False

    def chat_norms(self, query: str) -> list[dict]:
        candidates = [{"category": norm.category, "content": norm.content, "shared_limit": norm.shared_limit}
                      for norm in self.limits]
        return [{"category": item["category"], "content": item["content"]}
                for item in select_norms(candidates, query)]

    def allows(
        self, draft: ReflectionDraft, use: Use, *, query: str = "", material: dict[str, dict] | None = None,
    ) -> bool:
        if use == "share" and self.unresolved_limit:
            return False
        text = f"{draft.topic} {draft.content} {draft.applicability}"
        # A title or pronoun can omit the very subject named by the original.
        # Uncited neighbours are withdrawal dependencies, never topic evidence.
        cited = " ".join((material or {}).get(c.event_id, {}).get("content", c.quote)[:1800]
                         for c in draft.citations)
        terms = _terms(text + " " + cited)
        for norm in self.limits:
            if norm.category != "boundary":
                continue
            rule = norm.content
            subject = _subject(rule)
            related = not subject or bool(subject.intersection(terms))
            # A pronoun on its own cannot establish a safe different subject.
            # Acknowledging uncertainty or reviewing a mistake remains possible.
            if (_GUESS.search(rule) and (related or _PRONOUN.search(draft.content))
                    and _infers_motive(draft)):
                return False
            if not related:
                continue
            if is_proactive_limit(rule):
                if use == "share" or (use == "chat" and subject and not subject.intersection(_terms(query))):
                    return False
                continue
            if _MENTION.search(rule):
                return False
            if _PROTECTED_ACTION.search(rule) and _PROPOSED_JOKE.search(text):
                return False
        return True


@dataclass(frozen=True)
class PersonaChatState:
    entries: list[dict[str, Any]] = field(default_factory=list)
    norms: list[dict[str, Any]] = field(default_factory=list)
    before_dispatch: Callable[[], Awaitable[None]] | None = field(default=None, repr=False, compare=False)


async def read_policy(
    db_path: str, evidence: JournalEvidenceReader,
    allow_event: Callable[[dict, str], Awaitable[bool]], *,
    user_id: str, persona_id: str, session_id: str = "",
) -> ReflectionPolicy:
    """Resolve scope and independently validate each confirmation before use."""
    candidates = await effective_relationship_norms(
        db_path, user_id=user_id, persona_id=persona_id, session_id=session_id,
    )
    if not candidates:
        return ReflectionPolicy(())
    sources = await evidence.user_confirmations(user_id, {g for n in candidates for g in n.source_groups})
    valid = []
    unresolved = False
    for norm in candidates:
        for group in norm.source_groups:
            event = sources.get(group)
            if not event or not await allow_event(event, norm.source_persona_id):
                continue
            original = " ".join(event["content"].split()).casefold()
            if norm.source_persona_id == persona_id:
                if " ".join(norm.content.split()).casefold() != original:
                    continue
            elif not norm.shared_limit or norm.shared_limit.casefold() not in original:
                continue
            valid.append(norm)
            break
        else:
            unresolved |= norm.category == "boundary"
    return ReflectionPolicy(tuple(valid), unresolved)
