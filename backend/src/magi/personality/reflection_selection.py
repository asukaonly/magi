"""Local features for choosing already authorized journal interpretations."""

from __future__ import annotations

from dataclasses import dataclass, replace
import re
from typing import Any, Mapping

from .reflection_models import PersonaReflection
from .reflection_situation import ReflectionSituation, partial_pairs

_PLACEHOLDER = re.compile(r"(?:high|medium|low|n/?a|none|always|高|中|低|无|通用|任何时候)", re.I)
_LATIN = re.compile(r"[a-z0-9_]{2,}")


@dataclass(frozen=True, slots=True, repr=False)
class ReflectionCandidate:
    thought: PersonaReflection
    user_quotes: tuple[str, ...]

    @classmethod
    def from_validated(
        cls, thought: PersonaReflection, material: Mapping[str, dict[str, Any]],
    ) -> ReflectionCandidate:
        """Call after validating authorship, lineage and usage restrictions."""
        return cls(thought, tuple(
            c.quote for c in thought.citations if material[c.event_id]["author_type"] == "user"
        ))

    @property
    def scope(self) -> str:
        value = self.thought.applicability.strip()
        return "" if _PLACEHOLDER.fullmatch(value) else value


@dataclass(frozen=True, slots=True)
class Similarity:
    semantic: float | None = None
    topic: float | None = None
    scope: float | None = None


def _matches(terms: frozenset[str], text: str) -> frozenset[str]:
    """Match segmented CJK cues literally and Latin words at word boundaries."""
    normalized = text.casefold()
    words = {
        word.removesuffix("s") if len(word) > 4 and not word.endswith("ss") else word
        for word in _LATIN.findall(normalized)
    }
    return frozenset(term for term in terms if (
        term in words if term.isascii() else term in normalized
    ))


@dataclass(frozen=True, slots=True, repr=False)
class ReflectionMatch:
    topic: frozenset[str]
    evidence: frozenset[str]
    scope: frozenset[str]
    perspective: frozenset[str]
    previous: frozenset[str]
    previous_topic: frozenset[str]
    supported: frozenset[str]
    repeated: frozenset[str]

    @classmethod
    def compare(cls, item: ReflectionCandidate, cues: ReflectionSituation) -> ReflectionMatch:
        thought = item.thought
        quotes = "\n".join(item.user_quotes)
        subject = "\n".join((thought.topic, quotes, item.scope))
        return cls(
            _matches(cues.current, thought.topic), _matches(cues.current, quotes),
            _matches(cues.current, item.scope), _matches(cues.current, thought.content),
            _matches(cues.previous, subject), _matches(cues.previous, thought.topic),
            _matches(cues.supported, subject),
            _matches(cues.mentioned, thought.topic),
        )


@dataclass(frozen=True, slots=True)
class ReflectionDecision:
    thought_id: str
    route: str
    reason: str
    score: float
    semantic: float | None
    support: tuple[str, ...]
    admitted_by: str
    selected: bool = False


@dataclass(frozen=True, slots=True, repr=False)
class ReflectionSelection:
    selected: tuple[PersonaReflection, ...]
    decisions: tuple[ReflectionDecision, ...]

    def diagnostic_counts(self) -> dict[str, int]:
        """Return only bounded, content-free counters for a chat selection."""
        counts = {"eligible": len(self.decisions), "selected": len(self.selected)}
        for item in self.decisions:
            key = f"selected_{item.route}" if item.selected else f"skipped_{item.reason}"
            counts[key] = counts.get(key, 0) + 1
            if item.semantic is None:
                counts["without_vector"] = counts.get("without_vector", 0) + 1
        return counts


def _admit(
    item: ReflectionCandidate, cues: ReflectionSituation, match: ReflectionMatch, similarity: Similarity,
) -> tuple[str, str]:
    """Require an independent cue before spending any of the two context slots."""
    if not cues.current:
        return "none", "no_content"
    body = similarity.semantic or 0.0
    topic = similarity.topic or 0.0
    scope = similarity.scope or 0.0
    applicable_view = min(scope, body) >= 0.45 and (scope + body) / 2 >= 0.51
    subject = match.topic | match.evidence
    corroborated = bool(subject & (match.scope | match.perspective | match.supported))
    # A short substring in a quote may cut across a different word. Never
    # treat that accidental match as an event or a reason to fall back to analogy.
    if (len(subject) == 1 and not (match.topic or corroborated or match.previous)
            and not (match.scope or match.perspective)):
        term = next(iter(subject))
        if (re.fullmatch(r"[\u3400-\u9fff]{2}", term)
                and all(term in partial_pairs(quote) for quote in item.user_quotes if term in quote)):
            return "none", "partial_quote"
    if subject and (corroborated or len(subject) > 1 or similarity.semantic is None
                    or max(body, topic) >= 0.40):
        return "episode", "current_subject"

    # An unresolved question is about a specific incident. Do not transfer
    # speculation about the participants to a different person or event.
    if item.thought.kind == "open_question":
        return "none", "unanchored_question"
    if match.previous and (match.perspective or body >= 0.32 or similarity.semantic is None):
        return "continuation", "previous_subject"
    # A repeated word in two fields of the same interpretation is one clue.
    # Without a subject or continuation, require independent situation support.
    if not subject and not match.previous:
        focus = match.scope | match.perspective
        if (len(focus) == 1 and match.scope == match.perspective
                and not (scope >= 0.55 and body >= 0.55 and topic >= 0.40)):
            return "none", "single_repeated_cue"
        if not focus and item.scope and any(
            pair in item.scope and pair in item.thought.content for pair in cues.fragments
        ):
            return "none", "partial_situation"
    if match.scope and (match.perspective or len(match.scope) > 1 or body >= 0.44):
        return "application", "applicable_cue"
    if match.perspective and (body >= 0.50 or len(match.perspective) > 1 or applicable_view):
        return "application", "perspective_cue"

    # A similar situation can recur in a different story. A scope and the
    # viewpoint should independently agree, especially on a short follow-up.
    if len(cues.current) >= 2 or cues.previous:
        if applicable_view:
            return "analogy", "applicability_and_view"
        if cues.previous and topic >= 0.42 and body >= 0.45:
            return "analogy", "topic_and_view"
        if (body >= 0.61 and (similarity.topic is None or max(topic, scope) >= 0.40)
                or body >= 0.55 and topic >= 0.40 and scope >= 0.40):
            return "analogy", "strong_paraphrase"
    return "none", "insufficient_support"


def _priority(match: ReflectionMatch, similarity: Similarity) -> float:
    """Prefer a supported current focus over repeated or incidental references."""
    return (
        (similarity.semantic or 0.0)
        + 0.20 * (similarity.scope or 0.0)
        + 0.18 * bool(match.topic)
        + 0.15 * bool(match.evidence)
        + 0.14 * bool(match.scope)
        + 0.08 * bool(match.perspective)
        + 0.12 * bool(match.previous_topic)
        + 0.06 * bool(match.supported)
        - 0.06 * bool(match.repeated - match.topic - match.previous_topic)
    )


def select_reflections(
    items: list[ReflectionCandidate], cues: ReflectionSituation, similarities: Mapping[str, Similarity],
) -> ReflectionSelection:
    """Choose up to two complementary thoughts without rewarding a large pool."""
    decisions = []
    anchors = []
    for item in items:
        values = similarities.get(item.thought.id, Similarity())
        match = ReflectionMatch.compare(item, cues)
        route, reason = _admit(item, cues, match, values)
        score = _priority(match, values)
        support = tuple(name for name in (
            "topic", "evidence", "scope", "perspective", "previous", "previous_topic", "supported", "repeated",
        ) if getattr(match, name))
        decisions.append(ReflectionDecision(
            thought_id=item.thought.id, route=route, reason=reason, score=score,
            semantic=values.semantic, support=support, admitted_by=reason if route != "none" else "",
        ))
        anchors.append(match.topic | match.evidence | match.scope | match.previous)

    selected: list[PersonaReflection] = []
    used: set[str] = set()
    # Rank current evidence before an interpretation of an elliptical reply.
    # An independent, applicable point of view can still beat a passing mention.
    has_episode = any(d.route == "episode" for d in decisions)
    order = sorted(range(len(items)), key=lambda i: (
        not (has_episode and decisions[i].route == "continuation"),
        decisions[i].score, items[i].thought.created_at,
    ), reverse=True)
    for i in order:
        thought = items[i].thought
        decision = decisions[i]
        if decision.route == "none":
            continue
        if len(selected) >= 2:
            decisions[i] = replace(decision, reason="budget")
            continue
        if selected:
            # A second slot must add a distinct, anchored perspective. A
            # loose analogy must never force its source story into a new one.
            if (decision.route in {"analogy", "continuation"}
                    or (not anchors[i] - used and (not anchors[i] or thought.kind == selected[0].kind))):
                decisions[i] = replace(decision, reason="no_added_focus")
                continue
        selected.append(thought)
        used.update(anchors[i])
        decisions[i] = replace(decision, selected=True)
    return ReflectionSelection(tuple(selected), tuple(decisions))
