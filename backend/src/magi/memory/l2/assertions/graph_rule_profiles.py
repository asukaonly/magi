"""Profile declarations and normalization for graph-derived assertion rules."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

from ....core.logger import get_logger
from ....identity.defaults import CANONICAL_LOCAL_USER
from ..ontology import ASSERTION_FAMILY_ALLOWLIST, ENTITY_TYPE_REGISTRY, PREDICATE_REGISTRY
from .promotion import (
    SourceStrengthPreset,
)

logger = get_logger(__name__)


_VALUE_STRATEGIES = frozenset({"canonical_name", "object_id", "object_slug"})


_DEFAULT_USER_ENTITY_ID = f"user:{CANONICAL_LOCAL_USER}"


_PROFILE_INTEREST_OBJECT_TYPES = (
    "topic",
    "media",
    "person",
    "group",
    "organization",
    "product",
    "technology",
    "activity",
)


_PROFILE_INTEREST_MIN_DISTINCT_DAYS = 2


class _DerivedAssertionProfile(Protocol):
    profile_id: str
    source_types: frozenset[str]
    derived_assertion_specs: tuple[dict[str, Any], ...]
    allowed_assertion_families: frozenset[str]
    allowed_assertion_traits: frozenset[str] | None

    @property
    def effective_structured_allowed_predicates(self) -> frozenset[str]: ...

    @property
    def effective_structured_allowed_entity_types(self) -> frozenset[str]: ...


@dataclass(slots=True, frozen=True)
class GraphDerivedAssertionRule:
    """Declarative rule for deriving assertions from accumulated graph edges."""

    rule_id: str
    source_predicates: tuple[str, ...]
    trait_family: str
    trait_name_template: str
    min_observations: int = 1
    min_distinct_days: int = 0
    source_types: tuple[str, ...] = field(default_factory=tuple)
    source_domains: tuple[str, ...] = field(default_factory=lambda: ("external_activity",))
    value_strategy: str = "canonical_name"
    object_types: tuple[str, ...] = field(default_factory=tuple)
    signal_preset: SourceStrengthPreset | str = SourceStrengthPreset.PASSIVE_EXPOSURE
    durable_permitted: bool = False
    durable_min_observations: int = 6
    durable_min_distinct_days: int = 3
    durable_min_span_days: float = 14.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "rule_id", str(self.rule_id).strip())
        object.__setattr__(
            self,
            "source_predicates",
            tuple(
                str(predicate).strip().upper()
                for predicate in self.source_predicates
                if str(predicate).strip()
            ),
        )
        object.__setattr__(self, "trait_family", str(self.trait_family).strip().casefold())
        object.__setattr__(self, "trait_name_template", str(self.trait_name_template).strip())
        object.__setattr__(self, "min_observations", max(1, int(self.min_observations or 1)))
        object.__setattr__(self, "min_distinct_days", max(0, int(self.min_distinct_days or 0)))
        object.__setattr__(
            self,
            "source_types",
            tuple(
                str(source_type).strip().casefold()
                for source_type in self.source_types
                if str(source_type).strip()
            ),
        )
        object.__setattr__(
            self,
            "source_domains",
            tuple(
                str(domain).strip().casefold()
                for domain in self.source_domains
                if str(domain).strip()
            ),
        )
        object.__setattr__(
            self, "value_strategy", str(self.value_strategy).strip() or "canonical_name"
        )
        object.__setattr__(
            self,
            "object_types",
            tuple(
                str(object_type).strip().casefold()
                for object_type in self.object_types
                if str(object_type).strip()
            ),
        )
        object.__setattr__(
            self,
            "signal_preset",
            SourceStrengthPreset.from_value(self.signal_preset),
        )
        object.__setattr__(self, "durable_permitted", bool(self.durable_permitted))
        object.__setattr__(
            self,
            "durable_min_observations",
            max(1, int(self.durable_min_observations or 1)),
        )
        object.__setattr__(
            self,
            "durable_min_distinct_days",
            max(1, int(self.durable_min_distinct_days or 1)),
        )
        object.__setattr__(
            self,
            "durable_min_span_days",
            max(0.0, float(self.durable_min_span_days or 0.0)),
        )


def builtin_interest_rule(*, min_observations: int = 3) -> GraphDerivedAssertionRule:
    """Return the host fallback rule for recent profile-worthy interests."""
    return GraphDerivedAssertionRule(
        rule_id="builtin.interested_in",
        source_predicates=("INTERESTED_IN",),
        trait_family="interest_profile",
        trait_name_template="interest.{object_slug}",
        min_observations=min_observations,
        min_distinct_days=_PROFILE_INTEREST_MIN_DISTINCT_DAYS,
        source_domains=("external_activity",),
        value_strategy="canonical_name",
        object_types=_PROFILE_INTEREST_OBJECT_TYPES,
        signal_preset=SourceStrengthPreset.PASSIVE_EXPOSURE,
    )


def build_graph_derived_rules_from_profiles(
    profiles: Mapping[str, _DerivedAssertionProfile] | Iterable[_DerivedAssertionProfile],
) -> tuple[GraphDerivedAssertionRule, ...]:
    """Compile plugin-contributed derived assertion specs into host-owned rules."""
    profile_values: Iterable[_DerivedAssertionProfile]
    if isinstance(profiles, Mapping):
        profile_values = profiles.values()
    else:
        profile_values = cast(Iterable[_DerivedAssertionProfile], profiles)
    rules: list[GraphDerivedAssertionRule] = []
    for profile in profile_values:
        for index, spec in enumerate(profile.derived_assertion_specs):
            rule = _rule_from_profile_spec(profile=profile, spec=spec, index=index)
            if rule is not None:
                rules.append(rule)
    return tuple(rules)


def _rule_from_profile_spec(
    *,
    profile: _DerivedAssertionProfile,
    spec: dict[str, Any],
    index: int,
) -> GraphDerivedAssertionRule | None:
    source_predicates = _profile_rule_source_predicates(profile, spec, index)
    if not source_predicates:
        return None
    trait_family = _profile_rule_trait_family(profile, spec, index)
    if trait_family is None:
        return None
    trait_name_template = _profile_rule_trait_name_template(profile, spec, index)
    if trait_name_template is None:
        return None
    source_types = _profile_rule_source_types(profile, spec, index)
    if not source_types:
        return None
    value_strategy = _profile_rule_value_strategy(profile, spec, index)
    if value_strategy is None:
        return None
    object_types = _profile_rule_object_types(profile, spec, index)
    if object_types is None:
        return None
    signal_preset = _profile_rule_signal_preset(profile, spec, index)
    if signal_preset is None:
        return None
    durable_permitted = bool(spec.get("durable_permitted", False))
    if (
        durable_permitted
        and signal_preset is SourceStrengthPreset.PASSIVE_EXPOSURE
    ):
        logger.warning(
            "skipping passive derived assertion spec with durable promotion",
            profile_id=profile.profile_id,
            spec_index=index,
        )
        return None

    return GraphDerivedAssertionRule(
        rule_id=str(spec.get("rule_id") or f"{profile.profile_id}.derived.{index}").strip(),
        source_predicates=source_predicates,
        source_types=source_types,
        trait_family=trait_family,
        trait_name_template=trait_name_template,
        min_observations=max(1, int(spec.get("min_observations") or 1)),
        min_distinct_days=max(0, int(spec.get("min_distinct_days") or 0)),
        source_domains=_normalize_source_domains(spec.get("source_domains")),
        value_strategy=value_strategy,
        object_types=object_types,
        signal_preset=signal_preset,
        durable_permitted=durable_permitted,
        durable_min_observations=max(
            1,
            int(spec.get("durable_min_observations") or 6),
        ),
        durable_min_distinct_days=max(
            1,
            int(spec.get("durable_min_distinct_days") or 3),
        ),
        durable_min_span_days=max(
            0.0,
            float(spec.get("durable_min_span_days") or 14.0),
        ),
    )


def _profile_rule_signal_preset(
    profile: _DerivedAssertionProfile,
    spec: dict[str, Any],
    index: int,
) -> SourceStrengthPreset | None:
    raw_preset = str(spec.get("signal_preset") or "passive_exposure").strip()
    try:
        preset = SourceStrengthPreset.from_value(raw_preset)
    except ValueError:
        logger.warning(
            "skipping derived assertion spec with invalid signal preset",
            profile_id=profile.profile_id,
            spec_index=index,
        )
        return None
    if preset in {SourceStrengthPreset.AUTO, SourceStrengthPreset.DIRECT_USER}:
        logger.warning(
            "skipping derived assertion spec with host-reserved signal preset",
            profile_id=profile.profile_id,
            spec_index=index,
        )
        return None
    return preset


def _profile_rule_source_predicates(
    profile: _DerivedAssertionProfile,
    spec: dict[str, Any],
    index: int,
) -> tuple[str, ...] | None:
    source_predicates = _normalize_predicates(
        spec.get("source_predicates") or spec.get("source_predicate")
    )
    if not source_predicates or any(
        predicate not in PREDICATE_REGISTRY for predicate in source_predicates
    ):
        logger.warning(
            "skipping invalid derived assertion spec predicate",
            profile_id=profile.profile_id,
            spec_index=index,
        )
        return None
    if any(
        predicate not in profile.effective_structured_allowed_predicates
        for predicate in source_predicates
    ):
        logger.warning(
            "skipping derived assertion spec outside profile predicates",
            profile_id=profile.profile_id,
            spec_index=index,
        )
        return None
    return source_predicates


def _profile_rule_trait_family(
    profile: _DerivedAssertionProfile,
    spec: dict[str, Any],
    index: int,
) -> str | None:
    trait_family = str(spec.get("trait_family") or "").strip().casefold()
    if (
        trait_family not in ASSERTION_FAMILY_ALLOWLIST
        or trait_family not in profile.allowed_assertion_families
    ):
        logger.warning(
            "skipping invalid derived assertion spec family",
            profile_id=profile.profile_id,
            spec_index=index,
        )
        return None
    return trait_family


def _profile_rule_trait_name_template(
    profile: _DerivedAssertionProfile,
    spec: dict[str, Any],
    index: int,
) -> str | None:
    trait_name_template = str(spec.get("trait_name_template") or "").strip()
    if not trait_name_template or not _trait_template_allowed_by_profile(
        trait_name_template,
        profile.allowed_assertion_traits,
    ):
        logger.warning(
            "skipping derived assertion spec outside trait allowlist",
            profile_id=profile.profile_id,
            spec_index=index,
        )
        return None
    return trait_name_template


def _profile_rule_source_types(
    profile: _DerivedAssertionProfile,
    spec: dict[str, Any],
    index: int,
) -> tuple[str, ...] | None:
    source_types = _normalize_source_types(spec.get("source_types"), fallback=profile.source_types)
    if not source_types or not set(source_types).issubset(profile.source_types):
        logger.warning(
            "skipping derived assertion spec outside profile source_types",
            profile_id=profile.profile_id,
            spec_index=index,
        )
        return None
    return source_types


def _profile_rule_value_strategy(
    profile: _DerivedAssertionProfile,
    spec: dict[str, Any],
    index: int,
) -> str | None:
    value_strategy = str(spec.get("value_strategy") or "canonical_name").strip()
    if value_strategy not in _VALUE_STRATEGIES:
        logger.warning(
            "skipping invalid derived assertion spec value_strategy",
            profile_id=profile.profile_id,
            spec_index=index,
        )
        return None
    return value_strategy


def _profile_rule_object_types(
    profile: _DerivedAssertionProfile,
    spec: dict[str, Any],
    index: int,
) -> tuple[str, ...] | None:
    object_types = _normalize_object_types(spec.get("object_types"))
    if object_types:
        unknown_object_types = set(object_types) - ENTITY_TYPE_REGISTRY
        if unknown_object_types:
            logger.warning(
                "skipping derived assertion spec with unknown object types",
                profile_id=profile.profile_id,
                spec_index=index,
                object_types=sorted(unknown_object_types),
            )
            return None
        if not set(object_types).issubset(profile.effective_structured_allowed_entity_types):
            logger.warning(
                "skipping derived assertion spec outside profile object type allowlist",
                profile_id=profile.profile_id,
                spec_index=index,
                object_types=sorted(object_types),
            )
            return None

    return object_types


def _normalize_predicates(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, (list, tuple, set, frozenset)):
        values = list(value)
    else:
        return tuple()
    return tuple(str(item).strip().upper() for item in values if str(item).strip())


def _normalize_source_types(value: Any, *, fallback: frozenset[str]) -> tuple[str, ...]:
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, (list, tuple, set, frozenset)):
        values = list(value)
    else:
        values = list(fallback)
    return tuple(str(item).strip().casefold() for item in values if str(item).strip())


def _normalize_source_domains(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, (list, tuple, set, frozenset)):
        values = list(value)
    else:
        values = ["external_activity"]
    normalized = tuple(str(item).strip().casefold() for item in values if str(item).strip())
    return normalized or ("external_activity",)


def _normalize_object_types(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, (list, tuple, set, frozenset)):
        values = list(value)
    else:
        return tuple()
    return tuple(str(item).strip().casefold() for item in values if str(item).strip())


def _trait_template_allowed_by_profile(
    trait_name_template: str,
    allowed_traits: frozenset[str] | None,
) -> bool:
    if allowed_traits is None:
        return False
    template = trait_name_template.casefold()
    for allowed in allowed_traits:
        pattern = str(allowed).strip().casefold()
        if pattern.endswith(".*") and template.startswith(pattern[:-1]):
            return True
        if "{" not in template and template == pattern:
            return True
    return False
