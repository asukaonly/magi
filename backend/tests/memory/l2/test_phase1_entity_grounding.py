"""Phase 1 entity evidence and script contract tests."""

from __future__ import annotations

import pytest

from magi.memory.l2.claim_spans import ClaimSpanIndex
from magi.memory.l2.models import L2BatchEvent, L2EventWindow
from magi.memory.l2.pipeline.entity_grounding import (
    evidence_script_names,
    normalize_phase1_entity_contract,
)
from magi.memory.l2.pipeline.history_markdown import HISTORY_DOCUMENT_EVENT_TYPE


def _spans(content: str, *, event_type: str = "", source: str = "") -> ClaimSpanIndex:
    window = L2EventWindow(
        events=[
            L2BatchEvent(
                event_id="evt-1",
                content=content,
                event_type=event_type,
                source=source,
                author_type="user",
            )
        ]
    )
    return ClaimSpanIndex.build(window, {"evt-1": "E1"})


def _entity(
    surface: str,
    normalized_name: str,
    entity_type: str,
    *,
    alias_signals: list[str] | None = None,
    resolved_id: str | None = None,
    referent_kind: str = "entity",
) -> dict[str, object]:
    return {
        "referent_kind": referent_kind,
        "evidence_ref": "E1.S1",
        "surface": surface,
        "normalized_name": normalized_name,
        "entity_type": entity_type,
        "specificity": "concrete",
        "resolved_id": resolved_id,
        "is_new": resolved_id is None,
        "alias_signals": alias_signals or [],
        "confidence": 0.9,
    }


def test_translated_entity_label_cannot_rewrite_an_independent_claim() -> None:
    surface = "晨间散步"
    translated = "morning walk"
    payload: dict[str, object] = {
        "entities": [
            _entity(
                surface,
                translated,
                "activity",
                alias_signals=[translated],
            ),
            _entity("DIIV", "DIIV", "group"),
        ],
        "fact_claims": [
            {
                "assertion_mode": "asserted",
                "subject_ref": "user:self",
                "subject_type": "user",
                "predicate": "LIKES",
                "evidence_ref": "E1.S1",
                "object_ref": translated,
                "object_type": "activity",
            }
        ],
        "diagnostics": {"entity_status": "found"},
    }

    normalizations = normalize_phase1_entity_contract(
        payload,
        _spans(f"我喜欢{surface}，散步时经常听 DIIV。"),
    )

    entities = payload["entities"]
    assert isinstance(entities, list)
    assert entities[0]["normalized_name"] == surface
    assert entities[0]["alias_signals"] == []
    assert entities[1]["normalized_name"] == "DIIV"
    claims = payload["fact_claims"]
    assert isinstance(claims, list)
    assert claims[0]["object_ref"] == translated
    assert payload["diagnostics"] == {
        "entity_status": "found",
        "repaired_entity_name_count": 1,
        "dropped_entity_alias_count": 1,
    }
    assert normalizations


def test_keeps_same_script_normalization() -> None:
    payload: dict[str, object] = {
        "entities": [
            _entity(
                "有方向但不设具体目的地的旅行方式",
                "不设具体目的地的旅行方式",
                "concept",
            )
        ],
        "fact_claims": [],
    }

    normalize_phase1_entity_contract(
        payload,
        _spans("我喜欢有方向但不设具体目的地的旅行方式。"),
    )

    entities = payload["entities"]
    assert isinstance(entities, list)
    assert entities[0]["normalized_name"] == "不设具体目的地的旅行方式"


def test_does_not_rewrite_ambiguous_translated_claim_reference() -> None:
    translated = "unbound travel style"
    payload: dict[str, object] = {
        "entities": [
            _entity("随性旅行方式", translated, "concept"),
            _entity("自由旅行方式", translated, "concept"),
        ],
        "fact_claims": [
            {
                "evidence_ref": "E1.S1",
                "object_ref": translated,
                "object_type": "concept",
            }
        ],
    }

    normalize_phase1_entity_contract(
        payload,
        _spans("我在比较随性旅行方式和自由旅行方式。"),
    )

    claims = payload["fact_claims"]
    assert isinstance(claims, list)
    assert claims[0]["object_ref"] == translated


def test_chat_person_surfaces_do_not_supply_alternate_claim_references() -> None:
    payload = {"entities": [_entity("陈凯", "周凯", "person", alias_signals=["阿凯"])]}
    normalize_phase1_entity_contract(payload, _spans("陈凯、周凯和阿凯是同学。", source="chat"))
    [person] = payload["entities"]
    assert person["normalized_name"] == "陈凯"
    assert person["alias_signals"] == []


def test_keeps_only_aliases_observed_in_current_evidence() -> None:
    payload: dict[str, object] = {
        "entities": [
            _entity(
                "微信",
                "WeChat",
                "software",
                alias_signals=["WeChat", "Weixin"],
            )
        ],
        "fact_claims": [],
    }

    normalize_phase1_entity_contract(
        payload,
        _spans("我在微信（WeChat）上和朋友聊天。"),
    )

    entities = payload["entities"]
    assert isinstance(entities, list)
    assert entities[0]["normalized_name"] == "微信"
    assert entities[0]["alias_signals"] == ["WeChat"]


def test_drops_entity_absent_from_current_evidence() -> None:
    payload: dict[str, object] = {
        "entities": [_entity("历史里的项目", "历史里的项目", "project")],
        "fact_claims": [],
        "diagnostics": {"entity_status": "found"},
    }

    normalize_phase1_entity_contract(payload, _spans("今天只记录了散步。"))

    assert payload["entities"] == []
    assert payload["diagnostics"] == {
        "entity_status": "none",
        "rejected_entity_count": 1,
    }


def test_drops_proposition_candidate_without_dropping_claim() -> None:
    action = "今年秋天去海边"
    payload: dict[str, object] = {
        "entities": [_entity(action, action, "activity", referent_kind="proposition")],
        "fact_claims": [
            {
                "assertion_mode": "asserted",
                "subject_ref": "user:self",
                "subject_type": "user",
                "predicate": "PLANS_TO",
                "object_ref": action,
                "object_type": "activity",
            }
        ],
    }

    normalize_phase1_entity_contract(payload, _spans(f"我计划{action}。"))

    assert payload["entities"] == []
    assert payload["fact_claims"] == [
        {
            "assertion_mode": "asserted",
            "subject_ref": "user:self",
            "subject_type": "user",
            "predicate": "PLANS_TO",
            "object_ref": action,
            "object_type": "activity",
        }
    ]
    assert payload["diagnostics"] == {
        "entity_status": "none",
        "rejected_entity_count": 1,
        "rejected_non_entity_count": 1,
    }


def test_semantic_referent_kind_separates_propositions_from_entities() -> None:
    sentence_like = "慢悠悠的晨间散步和随性觅食"
    payload: dict[str, object] = {
        "entities": [
            _entity(sentence_like, sentence_like, "activity", referent_kind="proposition"),
            _entity("攀岩", "攀岩", "activity"),
            _entity("陶艺", "陶艺", "skill"),
            _entity("Magi 记忆重构", "Magi 记忆重构", "project"),
        ],
        "fact_claims": [],
    }

    normalize_phase1_entity_contract(
        payload,
        _spans(f"我喜欢{sentence_like}，也在练习攀岩和陶艺，并参与 Magi 记忆重构。"),
    )

    entities = payload["entities"]
    assert isinstance(entities, list)
    assert [entity["normalized_name"] for entity in entities] == [
        "攀岩",
        "陶艺",
        "Magi 记忆重构",
    ]


def test_preserves_verified_existing_entity_identity_even_for_sentence_like_title() -> None:
    title = "I Want to Hold Your Hand"
    payload: dict[str, object] = {
        "entities": [
            _entity(
                title,
                title,
                "media",
                resolved_id="media:existing-title",
            )
        ],
        "fact_claims": [],
    }

    spans = _spans(f"I listened to {title}.")
    normalize_phase1_entity_contract(payload, spans)

    assert payload["entities"] == [
        {
            "_evidence_span": spans.by_ref["E1.S1"],
            "referent_kind": "entity",
            "surface": title,
            "normalized_name": title,
            "entity_type": "media",
            "specificity": "concrete",
            "resolved_id": "media:existing-title",
            "is_new": False,
            "alias_signals": [],
            "confidence": 0.9,
        }
    ]


@pytest.mark.parametrize("source,event_type", [
    ("history_import", HISTORY_DOCUMENT_EVENT_TYPE),
    ("local_documents", "SOURCE_EVENT"),
    ("obsidian_vault", "SOURCE_EVENT"),
    ("manual_entry", "manual_entry.note"),
])
def test_drops_document_entity_found_only_in_blockquote(source, event_type) -> None:
    payload: dict[str, object] = {
        "entities": [_entity("引用中的项目", "引用中的项目", "project")],
        "fact_claims": [],
    }

    normalize_phase1_entity_contract(
        payload,
        _spans(
            "我自己的记录。\n\n> 引用中的项目",
            event_type=event_type,
            source=source,
        ),
    )

    assert payload["entities"] == []


def test_detects_scripts_from_non_assistant_current_evidence() -> None:
    window = L2EventWindow(
        events=[
            L2BatchEvent(
                event_id="evt-user",
                content="我最近在听 DIIV。",
                author_type="user",
            ),
            L2BatchEvent(
                event_id="evt-assistant",
                content="Русский контекст",
                author_type="assistant",
            ),
        ]
    )

    assert evidence_script_names(window) == ("Han", "Latin")


def test_only_the_named_sentence_authorizes_a_surface_and_its_aliases() -> None:
    spans = _spans("I use Orion. Its name used to be Atlas.")
    item = _entity("Orion", "Atlas", "software", alias_signals=["Atlas"])
    missing = item.copy()
    del missing["evidence_ref"]
    payload = {"entities": [
        missing, {**item, "evidence_ref": "E1.S2"},
        {**item, "evidence_text": "Orion"}, {**item, "_evidence_span": spans.by_ref["E1.S1"]},
        {**item, "supporting_event_ids": ["evt-1"]}, item,
    ]}
    normalize_phase1_entity_contract(payload, spans)
    [accepted] = payload["entities"]
    assert accepted["normalized_name"] == "Orion"
    assert accepted["alias_signals"] == []
    assert accepted["_evidence_span"] is spans.by_ref["E1.S1"]
