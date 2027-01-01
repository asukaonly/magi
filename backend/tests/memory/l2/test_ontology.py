"""Ontology admission and retrieval grouping contracts."""

import pytest
from magi.memory.l2.ontology import (
    are_predicates_synonymous,
    coerce_unknown_entity_type,
    expand_predicate_group,
    get_predicate_synonym_group,
    is_valid_entity_type,
    is_valid_open_predicate,
    normalize_entity_type,
    predicates_for_family,
    validate_assertion_candidate,
    validate_graph_shape,
)
from magi.memory.l2.ontology_aliases import canonicalize_predicate


@pytest.mark.parametrize(
    "value,normalized,valid,coerced",
    [
        ("service", "service", True, "service"),
        ("application", "software", True, "software"),
        ("dish", "food", True, "food"),
        (" Food ", "food", True, "food"),
        ("mystery_type", "mystery_type", False, "other"),
        ("none", "none", False, "other"),
        (None, None, False, "other"),
        ("  ", None, False, "other"),
    ],
)
def test_entity_type_normalization_and_unknown_admission(value, normalized, valid, coerced):
    assert normalize_entity_type(value) == normalized
    assert is_valid_entity_type(value) is valid
    assert coerce_unknown_entity_type(value) == coerced


@pytest.mark.parametrize(
    "predicate,object_type,reason",
    [
        ("DISLIKES", "food", None),
        ("DISLIKES", "health_metric", None),
        ("HAS_METRIC", "health_metric", None),
        ("HAS_METRIC", "food", "invalid_object_type"),
        ("LIVES_IN", "place", None),
        ("LIVES_IN", "organization", "invalid_object_type"),
        ("VISITED", "virtual_object", None),
        ("ON_PLATFORM", "food", "invalid_object_type"),
        ("adores food", "food", "invalid_predicate"),
        ("ALLERGIC_TO", "food", None),
        ("learning", "software", None),
        ("ASKED_ABOUT", "software", "low_value_predicate"),
        ("mentioned", "software", "low_value_predicate"),
        ("MAINTAINS", "software", None),
        ("KNOWS", "person", None),
        ("PREFERENCE_PROFILE", "concept", "reserved_assertion_predicate"),
        ("PREFERRED_FORM_OF_ADDRESS", "concept", "profile_signal_predicate"),
        ("LIKES", "concept", None),
    ],
)
def test_graph_shape_enforces_predicate_and_type_boundaries(predicate, object_type, reason):
    assert validate_graph_shape(predicate=predicate, object_type=object_type) == (reason is None, reason)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("PREFERRED_ADDRESS", "PREFERRED_FORM_OF_ADDRESS"),
        ("call me", "PREFERRED_FORM_OF_ADDRESS"),
        ("name", "REAL_NAME"),
    ],
)
def test_profile_signal_aliases_keep_canonical_ownership(value, expected):
    assert canonicalize_predicate(value) == expected


@pytest.mark.parametrize("family", ["personality_core", "taste_profile"])
def test_assertion_admission_rejects_unsupported_families(family):
    assert validate_assertion_candidate({"trait_family": family}) == (False, "invalid_trait_family")


@pytest.mark.parametrize(
    "left,right,group,related",
    [
        ("LIKES", "INTERESTED_IN", "affinity", True),
        ("USES", "WORKS_WITH", "usage", True),
        ("VISITED", "ATTENDED", "visit", True),
        ("LIKES", "DISLIKES", "affinity", False),
        ("USES", "LIKES", "usage", False),
        ("HAS_METRIC", "LIKES", None, False),
        ("CREATES", "OWNS", None, False),
        ("DISLIKES", "LIKES", "aversion", False),
    ],
)
def test_predicate_groups_expand_related_relations_without_conflating_opposites(
    left, right, group, related
):
    assert get_predicate_synonym_group(left) == group
    assert are_predicates_synonymous(left, right) is related
    assert (right in expand_predicate_group([left])) is related


@pytest.mark.parametrize(
    "predicate,valid",
    [
        ("LEARNING", True),
        ("ALLERGIC_TO", True),
        ("HAS_2_CATS", True),
        ("learning", False),
        ("foo bar", False),
        ("", False),
        ("_LEADING", False),
    ],
)
def test_open_predicate_syntax(predicate, valid):
    assert is_valid_open_predicate(predicate) is valid


@pytest.mark.parametrize(
    "family,expected",
    [
        ("preference", {"LIKES", "DISLIKES", "INTERESTED_IN", "FOLLOWS"}),
        ("relationship", {"KNOWS", "FAMILY_OF", "INTERACTED_WITH", "MEMBER_OF", "WORKS_AT"}),
        (
            "activity",
            {
                "VISITED",
                "ATTENDED",
                "VIEWED",
                "LISTENED",
                "USES",
                "USED",
                "EXECUTED",
                "WORKS_WITH",
                "COMMITTED",
                "CHECKED_OUT",
                "MERGED",
                "REBASED",
            },
        ),
        ("profile_fact", {"LIVES_IN", "WORKS_AT", "MEMBER_OF", "OWNS", "PROFICIENT_IN"}),
        ("nonexistent", None),
    ],
)
def test_retrieval_family_expands_exact_relation_set(family, expected):
    predicates = predicates_for_family(family)
    assert (None if predicates is None else set(predicates)) == expected


def test_expansion_preserves_ungrouped_predicates_and_removes_duplicates():
    assert expand_predicate_group(["LIKES", "CREATES", "LIKES"]) == [
        "CREATES",
        "INTERESTED_IN",
        "LIKES",
    ]
