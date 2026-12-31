"""Extraction profiles for source-specific unified L2 constraints."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from typing import Any, Literal

import yaml
from magi_plugin_sdk import ExtractionProfileSpec

from ...events.first_context import FIRST_CONTEXT_STORY_INTERACTION_KIND
from ..event_contracts import MemoryDomain, MemoryEvent
from .document_policy import PERSONAL_DOCUMENT_INSTRUCTIONS, is_personal_document
from .ontology import (
    ASSERTION_FAMILY_ALLOWLIST,
    ENTITY_TYPE_REGISTRY,
    PREDICATE_REGISTRY,
)
from ...utils.packaged_paths import get_backend_root

logger = logging.getLogger(__name__)

_PASSIVE_ACTIVITY_ENTITY_INSTRUCTIONS = """\
Passive external-activity observations (such as browser visits, feed items, or
window/page titles) contain raw UI text, not pre-validated entity names.

Entity hygiene rules for passive observations:
- Extract only concise, reusable named referents verbatim grounded in the text
  (applications, websites/platforms, organizations, projects, people, concrete
  named creative works, or concise reusable topics).
- Do not extract notification-prefixed page titles (e.g., "(6 封私信) ..."),
  full sentences, questions, article/post headlines, search query strings, or
  ephemeral livestream/channel room titles as catalog entities.
- Classify websites, apps, online communities, and developer portals (such as
  GitHub, Douban, or Apple Developer) as software (or service when referring
  to a service offering), real or historical individuals as person, and reserve
  media strictly for named songs, albums, films, books, podcasts, or creative works.
"""

_CONVERSATION_AUTHORSHIP_INSTRUCTIONS = """\
Only the user's own explicit self-reports can describe the user. A USER role
identifies the message sender, not the author of everything pasted inside it.
Exclude quoted replies, embedded transcripts, code, tool results and third-party
statements; preserve the actual subject and assertion_mode. Assistant suggestions
and questions are context, never independent evidence of the user's identity or
preferences. An ambiguous acknowledgement must not turn an assistant suggestion
into a user fact. Explicit unambiguous confirmation follows the bounded contextual
evidence rules and must cite both the current user quote and its antecedent. Keep negation, uncertainty,
conditions and historical time scope; task instructions alone are not durable
preferences. Cite the exact user-authored passage, not a paraphrase from context.

Separate identity from addressing: an ordinary self-introduction ("我叫林舟" /
"My name is Robin") asserts REAL_NAME unless the context identifies a nickname
or roleplay. A requested form of address ("请叫我小舟" / "Call me Robin") asserts
PREFERRED_FORM_OF_ADDRESS with assertion_mode=asserted, not request. Quotation
punctuation around the user's own name does not invalidate this self-report.
When a reply confirms one identity clause but denies a preference, extract the
confirmed identity and the explicit negative preference as separate claims.
For example, after "Your name is Robin and you like DIIV?", the reply
"The name is correct, but I dislike DIIV" yields REAL_NAME=Robin using
evidence_mode=confirmation and DISLIKES=DIIV using evidence_mode=direct.
Both claims have assertion_mode=asserted; "confirmation" is an evidence_mode,
never an assertion_mode. Do not miss the confirmed identity clause.
"""


ExtractionProfileProvider = Callable[[], Iterable[ExtractionProfileSpec]]


@dataclass(slots=True, frozen=True)
class ExtractionProfile:
    """Resolved extraction limits for one event source/profile."""

    profile_id: str
    source_types: frozenset[str] = field(default_factory=frozenset)
    event_types: frozenset[str] = field(default_factory=frozenset)
    allowed_entity_types: frozenset[str] = field(default_factory=lambda: ENTITY_TYPE_REGISTRY)
    allowed_predicates: frozenset[str] = field(default_factory=lambda: PREDICATE_REGISTRY)
    structured_allowed_entity_types: frozenset[str] | None = None
    structured_allowed_predicates: frozenset[str] | None = None
    allowed_assertion_families: frozenset[str] = field(
        default_factory=lambda: ASSERTION_FAMILY_ALLOWLIST
    )
    allow_graph: bool = True
    allow_assertion: bool = True
    extraction_instructions: str | None = None
    allowed_assertion_traits: frozenset[str] | None = None
    derived_assertion_specs: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    materialize_unreferenced_entity_hints: bool | None = None

    def allows_eager_unreferenced_entity_hints(self, *, passive_external: bool) -> bool:
        if self.materialize_unreferenced_entity_hints is not None:
            return self.materialize_unreferenced_entity_hints
        return not passive_external

    @property
    def effective_structured_allowed_entity_types(self) -> frozenset[str]:
        if self.structured_allowed_entity_types is not None:
            return self.structured_allowed_entity_types
        return self.allowed_entity_types

    @property
    def effective_structured_allowed_predicates(self) -> frozenset[str]:
        if self.structured_allowed_predicates is not None:
            return self.structured_allowed_predicates
        return self.allowed_predicates


_BUILTIN_YAML_PATH = get_backend_root() / "configs" / "l2_extraction_profiles.yaml"
_HOST_PROFILES = {
    "chat.user_message", "chat.first_context_story",
    "history_import.document", "history_import.chat", "source.default",
}


class _HostProfileSpec(ExtractionProfileSpec):
    """Bundled profiles own event-level routing and declare their write policy."""

    event_types: tuple[str, ...] = ()
    source_types: list[str]
    allowed_entity_types: list[str] | Literal["all"]
    allowed_predicates: list[str] | Literal["all"]
    allow_graph: bool
    allow_assertion: bool


def _allowlist(
    values: list[str] | Literal["all"], registry: frozenset[str], normalize: Callable[[str], str],
) -> frozenset[str]:
    if values == "all":
        return registry
    allowed = frozenset(normalize(item.strip()) for item in values if item.strip())
    if unknown := allowed - registry:
        raise ValueError(f"Unknown extraction profile values: {sorted(unknown)}")
    return allowed


def _compile_profile(spec: ExtractionProfileSpec) -> ExtractionProfile:
    """Resolve SDK and bundled declarations into the policy consumed by the pipeline."""
    sources = frozenset(source.strip().lower() for source in spec.source_types if source.strip())
    if spec.profile_id != "source.default" and not sources:
        raise ValueError("A source profile must declare a source type")
    traits = spec.allowed_assertion_traits
    instructions = (spec.phase1_instructions or "").strip() or (spec.extraction_instructions or "").strip()
    return ExtractionProfile(
        profile_id=spec.profile_id,
        source_types=sources,
        event_types=frozenset(spec.event_types) if isinstance(spec, _HostProfileSpec) else frozenset(),
        allowed_entity_types=_allowlist(spec.allowed_entity_types, ENTITY_TYPE_REGISTRY, str.lower),
        allowed_predicates=_allowlist(spec.allowed_predicates, PREDICATE_REGISTRY, str.upper),
        structured_allowed_entity_types=(
            _allowlist(spec.structured_allowed_entity_types, ENTITY_TYPE_REGISTRY, str.lower)
            if spec.structured_allowed_entity_types is not None else None
        ),
        structured_allowed_predicates=(
            _allowlist(spec.structured_allowed_predicates, PREDICATE_REGISTRY, str.upper)
            if spec.structured_allowed_predicates is not None else None
        ),
        allowed_assertion_families=_allowlist(spec.allowed_assertion_families, ASSERTION_FAMILY_ALLOWLIST, str.lower),
        allowed_assertion_traits=(
            frozenset(item.strip() for item in traits if item.strip()) if isinstance(traits, list) else None
        ),
        allow_graph=spec.allow_graph,
        allow_assertion=spec.allow_assertion,
        materialize_unreferenced_entity_hints=spec.materialize_unreferenced_entity_hints,
        extraction_instructions=instructions or None,
        derived_assertion_specs=tuple(rule.model_dump() for rule in spec.derived_assertion_specs),
    )


def _load_profiles_from_yaml(path: Path) -> dict[str, ExtractionProfile]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))["profiles"]
    if missing := _HOST_PROFILES - raw.keys():
        raise ValueError(f"Missing required extraction profiles: {sorted(missing)}")
    return {
        key: _compile_profile(_HostProfileSpec(profile_id=key, **values))
        for key, values in raw.items()
    }


@cache
def get_extraction_profiles() -> dict[str, ExtractionProfile]:
    """Load the packaged extraction policies once per worker."""
    return _load_profiles_from_yaml(_BUILTIN_YAML_PATH)


def build_extraction_profile_registry(
    plugin_profile_specs: Iterable[ExtractionProfileSpec] = (),
) -> dict[str, ExtractionProfile]:
    """Include validated source profiles without replacing host-owned policies."""
    profiles = get_extraction_profiles().copy()
    for spec in plugin_profile_specs:
        try:
            if not spec.profile_id.startswith("source.") or spec.profile_id in profiles:
                raise ValueError("A plugin must declare a unique source.* profile")
            profiles[spec.profile_id] = _compile_profile(spec)
        except ValueError as exc:
            logger.warning("Skipping invalid extraction profile %s: %s", spec.profile_id, exc)
    return profiles


def resolve_extraction_profile(
    event: MemoryEvent,
    profile_registry: dict[str, ExtractionProfile] | None = None,
) -> ExtractionProfile:
    """Resolve the extraction profile for a normalized event."""

    registry = profile_registry if profile_registry is not None else get_extraction_profiles()
    profile = registry[_default_profile_id_for_event(event, registry)]
    author_instructions = None
    if is_personal_document(source=event.source, event_type=event.event_type):
        author_instructions = PERSONAL_DOCUMENT_INSTRUCTIONS
    elif str(event.author_type).strip().casefold() == "user" and (
        event.source in {"chat", "codex_agent_history", "claude_code_agent_history"}
        or event.event_type == "history_import.chat"
    ):
        author_instructions = _CONVERSATION_AUTHORSHIP_INSTRUCTIONS
    elif (
        event.memory_domain == MemoryDomain.EXTERNAL_ACTIVITY
        and str(event.author_type).strip().casefold() == "external"
    ):
        author_instructions = _PASSIVE_ACTIVITY_ENTITY_INSTRUCTIONS
    if author_instructions:
        instructions = "\n\n".join(
            part
            for part in (author_instructions, profile.extraction_instructions)
            if part
        )
        return replace(profile, extraction_instructions=instructions)
    return profile


def _default_profile_id_for_event(
    event: MemoryEvent,
    registry: dict[str, ExtractionProfile],
) -> str:
    metadata = event.metadata_json if isinstance(event.metadata_json, dict) else {}
    if (
        str(metadata.get("interaction_kind") or "").strip().lower()
        == FIRST_CONTEXT_STORY_INTERACTION_KIND
    ):
        return "chat.first_context_story"
    source = (event.source or "").strip().lower()
    event_type = (event.event_type or "").strip().lower()
    source_matches = [
        (profile_id, profile)
        for profile_id, profile in registry.items()
        if source and source in profile.source_types
    ]
    for profile_id, profile in source_matches:
        if profile.event_types and event_type in profile.event_types:
            return profile_id
    for profile_id, profile in source_matches:
        if not profile.event_types:
            return profile_id
    if not source or source == "chat" or is_personal_document(
        source=event.source or "",
        event_type=event.event_type or "",
    ):
        return "chat.user_message"
    return "source.default"
