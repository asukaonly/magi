"""Local features for choosing already authorized journal interpretations."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Mapping

from .reflection_models import PersonaReflection
from .reflection_situation import ReflectionSituation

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
            _matches(cues.previous, subject), _matches(cues.supported, subject),
            _matches(cues.mentioned, thought.topic),
        )
