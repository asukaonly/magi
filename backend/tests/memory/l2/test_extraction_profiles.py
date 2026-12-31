from __future__ import annotations

from _shared.memory_events import projected_event
import pytest
import yaml
from pydantic import ValidationError
from dataclasses import replace

import time

from magi.events.events import EventTypes
from magi_plugin_sdk import ExtractionProfileSpec


def _plugin_profile_specs() -> list[ExtractionProfileSpec]:
    return [
        ExtractionProfileSpec(
            profile_id="source.calendar",
            source_types=["calendar"],
            allowed_entity_types=["activity", "event", "place", "organization"],
            allowed_predicates=["ATTENDED", "PLANS_TO", "VISITED"],
            allow_graph=True,
            allow_assertion=False,
        ),
        ExtractionProfileSpec(
            profile_id="source.chrome_history",
            source_types=["chrome_history"],
            allowed_entity_types=[
                "product",
                "software",
                "technology",
                "media",
                "person",
                "organization",
                "topic",
            ],
            allowed_predicates=[
                "VISITED",
                "USES",
                "INTERESTED_IN",
                "FOLLOWS",
                "VIEWED",
                "WORKS_WITH",
            ],
            allow_graph=True,
            allow_assertion=False,
            extraction_instructions=(
                "Preserve the source title language/script. "
                "Do NOT infer the content entity name from URL domains."
            ),
        ),
        ExtractionProfileSpec(
            profile_id="source.netease_music",
            source_types=["netease_music"],
            allowed_entity_types=["media", "person", "group"],
            allowed_predicates=["LISTENED", "LIKES", "INTERESTED_IN"],
            allowed_assertion_families=["preference_profile"],
            allow_graph=True,
            allow_assertion=True,
            extraction_instructions="NetEase Cloud Music listening profile.",
        ),
        ExtractionProfileSpec(
            profile_id="source.git_activity",
            source_types=["git_activity"],
            allowed_entity_types=["software", "technology", "topic"],
            allowed_predicates=[
                "COMMITTED",
                "CHECKED_OUT",
                "MERGED",
                "REBASED",
                "WORKS_WITH",
                "USES",
            ],
            allow_graph=True,
            allow_assertion=False,
        ),
        ExtractionProfileSpec(
            profile_id="source.terminal_history",
            source_types=["terminal_history"],
            allowed_entity_types=["software", "technology"],
            allowed_predicates=["EXECUTED", "USED", "USES"],
            allow_graph=True,
            allow_assertion=False,
        ),
        ExtractionProfileSpec(
            profile_id="source.screen_time",
            source_types=["screen_time"],
            allowed_entity_types=["software", "media"],
            allowed_predicates=["USES", "VIEWED"],
            allow_graph=True,
            allow_assertion=False,
        ),
    ]


def _make_event(*, source: str, content: str = "hello"):
    return projected_event(
        event_type=EventTypes.USER_MESSAGE, source=source, author_type='user', content=content,
        user_id='u1', session_id='s1', timestamp=time.time(),
    )


def _make_history_import_event(*, event_type: str = "history_import.document"):
    event = _make_event(
        source="history_import",
        content="# Notes\n\nI keep a weekly pottery practice.",
    )
    event.event_type = event_type
    return event


def test_default_chat_profile_exposes_full_allowlists():
    from magi.memory.l2.extraction_profiles import resolve_extraction_profile
    from magi.memory.l2.ontology import ENTITY_TYPE_REGISTRY, PREDICATE_REGISTRY

    profile = resolve_extraction_profile(_make_event(source="chat"))

    assert profile.profile_id == "chat.user_message"
    assert profile.allowed_entity_types == ENTITY_TYPE_REGISTRY
    assert profile.allowed_predicates == PREDICATE_REGISTRY
    assert profile.allow_assertion is True


@pytest.mark.parametrize(
    "interaction,expected",
    [("first_context_story", "chat.first_context_story"), ("chat", "chat.user_message")],
)
def test_first_context_metadata_selects_the_host_profile(interaction, expected):
    from magi.memory.l2.extraction_profiles import (
        get_extraction_profiles,
        resolve_extraction_profile,
    )

    event = _make_event(source="chat", content="还行")
    event.metadata_json = {
        "interaction_kind": interaction,
        "first_context": {
            "question_id": "recent_feeling",
            "question_text": "最近有哪件小事，让你心情有一点变化？",
        },
    }
    _assert_conversation_overlay(resolve_extraction_profile(event), get_extraction_profiles()[expected])


@pytest.mark.parametrize(
    "case_source,case_content",
    [
        pytest.param(
            "timeline", "Visited GitHub today", id="timeline_source_falls_back_to_source_default"
        ),
        pytest.param(
            "some_unknown_source", "data", id="unknown_source_falls_back_to_source_default"
        ),
    ],
)
def test_sources_without_specific_profiles_use_restricted_source_default(case_source, case_content):
    from magi.memory.l2.extraction_profiles import resolve_extraction_profile

    profile = resolve_extraction_profile(_make_event(source=case_source, content=case_content))
    assert profile.profile_id == "source.default"
    assert profile.allow_assertion is False
    assert "LIKES" not in profile.allowed_predicates
    assert "USES" in profile.allowed_predicates


def test_history_import_profiles_require_matching_source_and_event_type():
    from magi.memory.l2.extraction_profiles import resolve_extraction_profile

    document_profile = resolve_extraction_profile(_make_history_import_event())
    imported_chat_profile = resolve_extraction_profile(
        _make_history_import_event(event_type="history_import.chat")
    )
    wrong_source = _make_history_import_event()
    wrong_source.source = "chat"
    wrong_source_profile = resolve_extraction_profile(wrong_source)

    assert document_profile.profile_id == "history_import.document"
    assert document_profile.source_types == frozenset({"history_import"})
    assert document_profile.event_types == frozenset({"history_import.document"})
    assert document_profile.extraction_instructions is not None
    assert "historical documents, not live chat turns" in document_profile.extraction_instructions
    assert imported_chat_profile.profile_id == "history_import.chat"
    assert imported_chat_profile.event_types == frozenset({"history_import.chat"})
    assert imported_chat_profile.extraction_instructions is not None
    assert "not live chat messages" in imported_chat_profile.extraction_instructions
    assert wrong_source_profile.profile_id == "chat.user_message"


def test_event_specific_profile_wins_before_source_only_profile():
    from magi.memory.l2.extraction_profiles import (
        ExtractionProfile,
        get_extraction_profiles,
        resolve_extraction_profile,
    )

    registry = {
        "source.history_import_generic": ExtractionProfile(
            profile_id="source.history_import_generic",
            source_types=frozenset({"history_import"}),
        ),
        **get_extraction_profiles(),
    }

    profile = resolve_extraction_profile(
        _make_history_import_event(),
        profile_registry=registry,
    )

    assert profile.profile_id == "history_import.document"


@pytest.mark.parametrize("spec", _plugin_profile_specs(), ids=lambda spec: spec.profile_id)
def test_plugin_profile_routing_preserves_declared_constraints(spec):
    from magi.memory.l2.extraction_profiles import (
        build_extraction_profile_registry,
        resolve_extraction_profile,
    )
    from magi.memory.l2.ontology import ASSERTION_FAMILY_ALLOWLIST

    profiles = build_extraction_profile_registry(_plugin_profile_specs())
    profile = resolve_extraction_profile(
        _make_event(source=spec.source_types[0]), profile_registry=profiles
    )
    assert profile == profiles[spec.profile_id]
    assert profile.profile_id == spec.profile_id
    assert profile.source_types == frozenset(spec.source_types)
    assert profile.allowed_entity_types == frozenset(spec.allowed_entity_types)
    assert profile.allowed_predicates == frozenset(spec.allowed_predicates)
    assert profile.allow_graph is spec.allow_graph
    assert profile.allow_assertion is spec.allow_assertion
    assert profile.allowed_assertion_families == (
        frozenset({"preference_profile"})
        if spec.profile_id == "source.netease_music"
        else ASSERTION_FAMILY_ALLOWLIST
    )
    assert profile.extraction_instructions == spec.extraction_instructions
    assert profile.allowed_assertion_traits is None


# ── YAML config loading ──


def test_missing_host_registry_is_a_packaging_error(tmp_path):
    from magi.memory.l2.extraction_profiles import _load_profiles_from_yaml

    with pytest.raises(FileNotFoundError):
        _load_profiles_from_yaml(tmp_path / "missing.yaml")


def test_broken_host_policy_never_replaces_constraints_with_defaults(tmp_path):
    from magi.memory.l2.extraction_profiles import _load_profiles_from_yaml, _BUILTIN_YAML_PATH

    path = tmp_path / "profiles.yaml"
    path.write_text("profiles: [", encoding="utf-8")
    with pytest.raises(yaml.YAMLError):
        _load_profiles_from_yaml(path)
    data = yaml.safe_load(_BUILTIN_YAML_PATH.read_text(encoding="utf-8"))
    data["profiles"]["source.default"]["allowed_predicates"] = "misconfigured"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(ValueError, match="allowed_predicates"):
        _load_profiles_from_yaml(path)
    del data["profiles"]["source.default"]
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(ValueError, match="source.default"):
        _load_profiles_from_yaml(path)


@pytest.mark.parametrize("profile_id,sources,types", [
    ("source.bad_source", ["bad_source"], ["not_a_real_entity_type"]),
    ("source.custom", [], ["media"]),
    ("source.default", ["custom"], ["media"]),
])
def test_invalid_plugin_profile_never_changes_host_policies(profile_id, sources, types):
    from magi.memory.l2.extraction_profiles import build_extraction_profile_registry, get_extraction_profiles

    spec = ExtractionProfileSpec(profile_id=profile_id, source_types=sources, allowed_entity_types=types)
    assert build_extraction_profile_registry([spec]) == get_extraction_profiles()


def test_plugin_override_preserves_complete_host_registry_and_chat_resolution():
    from copy import deepcopy
    from magi.memory.l2.extraction_profiles import (
        build_extraction_profile_registry,
        get_extraction_profiles,
        resolve_extraction_profile,
    )

    baseline = deepcopy(get_extraction_profiles())
    profiles = build_extraction_profile_registry(
        [
            ExtractionProfileSpec(
                profile_id="chat.user_message",
                source_types=["chat"],
                allowed_entity_types=["software"],
                allowed_predicates=["USES"],
                allow_graph=False,
                allow_assertion=False,
                extraction_instructions="Replace the host policy",
            )
        ]
    )
    assert profiles == baseline
    assert get_extraction_profiles() == baseline
    _assert_conversation_overlay(
        resolve_extraction_profile(_make_event(source="chat"), profile_registry=profiles),
        baseline["chat.user_message"],
    )


@pytest.mark.parametrize("phase1,expected", [(None, "general"), ("  scoped  ", "scoped")])
def test_source_guidance_is_resolved_once(phase1, expected):
    from magi.memory.l2.extraction_profiles import build_extraction_profile_registry

    spec = ExtractionProfileSpec(
        profile_id="source.custom", source_types=["custom"],
        extraction_instructions="general", phase1_instructions=phase1,
    )
    profile = build_extraction_profile_registry([spec])[spec.profile_id]
    assert profile.extraction_instructions == expected


def test_unknown_profile_fields_are_rejected_at_the_plugin_boundary():
    with pytest.raises(ValidationError, match="unknown_materialization_mode"):
        ExtractionProfileSpec.model_validate({
            "profile_id": "source.custom",
            "source_types": ["custom"],
            "unknown_materialization_mode": "direct_write",
        })


@pytest.mark.parametrize(
    "source,event_type",
    [
        ("local_documents", "SOURCE_EVENT"),
        ("obsidian_vault", "SOURCE_EVENT"),
        ("manual_entry", "manual_entry.note"),
        ("history_import", "history_import.document"),
    ],
)
def test_document_instructions_preserve_plugin_permissions(source, event_type):
    from magi.memory.l2.extraction_profiles import (
        resolve_extraction_profile,
        build_extraction_profile_registry,
    )
    from magi.memory.l2.document_policy import PERSONAL_DOCUMENT_INSTRUCTIONS

    event = _make_event(source=source)
    event.event_type = event_type
    registry = build_extraction_profile_registry(
        [
            ExtractionProfileSpec(
                profile_id="source.restricted",
                source_types=[source],
                allowed_entity_types=["concept"],
                allowed_predicates=["REFERENCES"],
                allow_assertion=False,
                extraction_instructions="Keep the source restriction.",
            )
        ]
    )
    profile = resolve_extraction_profile(event, profile_registry=registry)
    assert PERSONAL_DOCUMENT_INSTRUCTIONS in profile.extraction_instructions
    if source != "history_import":
        assert profile.allow_assertion is False
        assert profile.allowed_predicates == frozenset({"REFERENCES"})
        assert "Keep the source restriction." in profile.extraction_instructions


@pytest.mark.parametrize(
    "source,event_type",
    [
        ("local_documents_search", "SOURCE_EVENT"),
        ("obsidian_vault_search", "SOURCE_EVENT"),
        ("chat", "UserMessage"),
        ("history_import", "history_import.chat"),
        ("local_documents", "UserMessage"),
    ],
)
def test_document_policy_is_scoped_to_document_events(source, event_type):
    from magi.memory.l2.document_policy import is_personal_document

    assert not is_personal_document(source=source, event_type=event_type)


def _assert_conversation_overlay(actual, baseline):
    assert "message sender" in actual.extraction_instructions
    if baseline.extraction_instructions:
        assert actual.extraction_instructions.endswith(baseline.extraction_instructions)
    assert replace(actual, extraction_instructions=baseline.extraction_instructions) == baseline


@pytest.mark.parametrize("source", ["codex_agent_history", "claude_code_agent_history"])
def test_conversation_authorship_policy_cannot_expand_plugin_permissions(source):
    from magi.memory.l2.extraction_profiles import build_extraction_profile_registry, resolve_extraction_profile
    registry = build_extraction_profile_registry([ExtractionProfileSpec(
        profile_id=f"source.{source}", source_types=[source],
        allowed_entity_types=["software"], allowed_predicates=["USES"],
        allow_graph=False, allow_assertion=False, extraction_instructions="Source constraints",
    )])
    actual = resolve_extraction_profile(_make_event(source=source), profile_registry=registry)
    _assert_conversation_overlay(actual, registry[f"source.{source}"])
    assert actual.allow_graph is False
    assert actual.allow_assertion is False
