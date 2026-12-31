"""Fact presentation preserves semantic targets without changing stored values."""

from __future__ import annotations

import sqlite3

import pytest

from magi.memory.l2.assertion_display import (
    FactCompleteness,
    SummaryPolicy,
    assertion_value_options,
    decorate_assertion_display,
    render_assertion_fact,
    render_assertion_display,
)


@pytest.fixture(autouse=True)
def _chinese_display_language():
    from magi.i18n import language_context
    with language_context("zh-CN"):
        yield


def _assertion(**overrides):
    return {
        "entity_id": "user:local_user",
        "entity_type": "user",
        "trait_family": "preference_profile",
        "trait_name": "preference.affinity",
        "trait_value": "like",
        "target_entity_id": "food:2d48737d923a52f99c571580dc8c9121",
        "target_entity_name": "草莓",
        "natural_summary": "用户喜欢草莓。",
        "source_domain": "user_authored",
        "status": "tentative",
        "temporal_scope": "stable",
        **overrides,
    }


@pytest.mark.parametrize(
    ("updates", "expected"),
    [
        ({"target_entity_name": None}, "用户喜欢草莓。"),
        ({}, "用户喜欢草莓。"),
        ({"trait_value": "dislike", "natural_summary": "用户不喜欢草莓。"}, "用户不喜欢草莓。"),
        ({"natural_summary": ""}, "用户喜欢草莓。"),
        ({"natural_summary": "", "trait_value": "dislike"}, "用户不喜欢草莓。"),
        (
            {
                "natural_summary": "",
                "trait_name": "interest.attention",
                "trait_value": "interested",
            },
            "用户关注草莓。",
        ),
        (
            {
                "natural_summary": "",
                "trait_name": "communication.address.preferred",
                "trait_value": "小林",
            },
            "用户希望被称为小林。",
        ),
        (
            {
                "natural_summary": "",
                "trait_name": "communication.address.disallowed",
                "trait_value": "老师",
            },
            "用户不希望被称为老师。",
        ),
        ({"natural_summary": "", "temporal_scope": "recent"}, "用户最近喜欢草莓。"),
        ({"natural_summary": "用户喜欢草莓和芒果。"}, "用户喜欢草莓和芒果。"),
        ({"natural_summary": "", "target_entity_name": None}, "用户喜欢尚未解析的对象。"),
        ({"natural_summary": "", "entity_type": "person", "entity_name": "小李"}, "小李喜欢草莓。"),
        (
            {"natural_summary": "", "entity_type": "person", "entity_name": None},
            "主体未解析的对象喜欢草莓。",
        ),
    ],
)
def test_complete_fact_rendering(updates, expected):
    source = _assertion(**updates)
    assert render_assertion_display(source, language="zh-CN") == expected
    assert source["trait_value"] == updates.get("trait_value", "like")


@pytest.mark.parametrize("target_name", ["苹果", None])
@pytest.mark.parametrize("identity", ["other:source:7b25f5fba4e85deabb059555a6852c16", "opaque-reference"])
def test_retained_summary_rejects_linked_identity_without_reinterpreting_time(identity, target_name):
    row = _assertion(
        target_entity_id=identity, target_entity_name=target_name,
        natural_summary=f"用户喜欢{identity}。", temporal_scope="recent",
    )
    fact = render_assertion_fact(row, language="zh-CN")
    assert fact.completeness == FactCompleteness.UNAVAILABLE
    assert fact.text is None
    assert "最近" not in render_assertion_display(row, language="zh-CN")
    assert identity not in render_assertion_display(row, language="zh-CN")
    assert row["natural_summary"] == f"用户喜欢{identity}。"


@pytest.mark.parametrize("subject_type", ["user", "person", "organization"])
def test_retained_summary_rejects_subject_identity(subject_type):
    row = _assertion(
        entity_type=subject_type, entity_id="opaque-subject", entity_name="小李",
        natural_summary="opaque-subject不喜欢草莓。 原文时间: 上周",
    )
    assert render_assertion_fact(row).completeness == FactCompleteness.UNAVAILABLE


@pytest.mark.parametrize(("trait", "value", "summary"), [
    ("communication.address.preferred", "user:local_user", "用户希望被称为user:local_user。"),
    ("identity.birth_date", "2000-01-02", "用户生日是2000-01-02。"),
    ("goal.intent", "研究 opaque-reference 的 API", "用户计划研究 opaque-reference 的 API。 原文时间: 明年"),
])
def test_literal_summary_keeps_identifier_spelling_as_grounded_literal(trait, value, summary):
    row = _assertion(
        trait_name=trait, trait_value=value, natural_summary=summary,
        target_entity_id="opaque-reference",
    )
    fact = render_assertion_fact(row)
    assert fact.text == summary
    assert fact.completeness == FactCompleteness.COMPLETE


def test_catalog_name_equal_to_linked_identity_is_unresolved():
    row = _assertion(
        natural_summary="", target_entity_id="opaque-reference", target_entity_name="opaque-reference",
    )
    fact = render_assertion_fact(row)
    assert fact.text == "用户喜欢尚未解析的对象。"
    assert fact.completeness == FactCompleteness.PARTIAL


def test_value_only_correction_does_not_invent_target():
    assert render_assertion_display({"value": "like"}, language="zh-CN") == "这条记录缺少完整事实描述。"
    assert render_assertion_display({"value": "dislike"}, language="en") == "A complete description of this record is unavailable."


def test_missing_summary_uses_requested_language():
    assert render_assertion_display(
        _assertion(natural_summary="", temporal_scope="recent", trait_value="dislike"), language="en"
    ) == "The user recently dislikes 草莓."


def test_only_canonical_target_routes_have_enum_editor():
    assert assertion_value_options(_assertion()) == ["like", "dislike"]
    assert assertion_value_options(_assertion(trait_name="communication.address.preferred")) is None
    assert assertion_value_options(_assertion(trait_name="goal.intent")) is None


@pytest.mark.asyncio
async def test_batch_names_preserve_distinct_objects_and_source_rows(tmp_path):
    db_path = str(tmp_path / "memory.db")
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE entity_catalog (entity_id TEXT, canonical_name TEXT, entity_type TEXT DEFAULT 'topic')")
        db.execute("CREATE TABLE entity_identity_redirects (source_entity_id TEXT, target_entity_id TEXT)")
        db.executemany("INSERT INTO entity_catalog (entity_id, canonical_name) VALUES (?, ?)", [
            ("food:first", "草莓"), ("food:second", "芒果"),
        ])
    sources = [
        _assertion(target_entity_id=target, natural_summary="")
        for target in ("food:first", "food:second", "food:opaque")
    ]
    results = await decorate_assertion_display(db_path, sources)
    assert [item["display_text"] for item in results] == [
        "用户喜欢草莓。", "用户喜欢芒果。", "用户喜欢尚未解析的对象。",
    ]
    assert all(item["trait_value"] == "like" for item in results)
    assert all(item["source_domain"] == "user_authored" for item in results)
    assert all(item["status"] == "tentative" for item in results)
    assert all("display_text" not in item for item in sources)


@pytest.mark.parametrize("value", ["food:opaque", "like", "literal without a known trait"])
def test_unknown_trait_never_guesses_value_semantics(value):
    assert render_assertion_display({"trait_name": "unregistered", "trait_value": value}, language="zh-CN") == "这条记录缺少完整事实描述。"


@pytest.mark.parametrize(("trait", "value", "expected"), [
    ("identity.real_name", "like", "用户姓名是like。"),
    ("goal.intent", "planned", "用户计划planned。"),
])
def test_known_literal_values_are_not_treated_as_internal_enums(trait, value, expected):
    assert render_assertion_display(
        _assertion(trait_name=trait, trait_value=value, natural_summary=""), language="zh-CN"
    ) == expected


@pytest.mark.parametrize("source", ["settings_profile", "user_authored", "user_feedback"])
def test_retained_fact_wording_has_the_same_contract_for_every_source(source):
    row = _assertion(source_domain=source, natural_summary="用户这周喜欢草莓。")
    assert render_assertion_fact(row).text == "用户这周喜欢草莓。"
    assert render_assertion_fact(row, summary_policy=SummaryPolicy.STRUCTURED_ONLY).text == "用户喜欢草莓。"
    assert row["natural_summary"] == "用户这周喜欢草莓。"


def test_description_completeness_is_separate_from_ui_placeholder_and_lifecycle():
    complete = render_assertion_fact(_assertion(status="tentative"))
    assert complete.completeness == FactCompleteness.COMPLETE
    assert complete.text == "用户喜欢草莓。"
    partial = render_assertion_fact(_assertion(natural_summary="", target_entity_name=None))
    assert partial.completeness == FactCompleteness.PARTIAL
    assert partial.text == "用户喜欢尚未解析的对象。"
    unavailable = render_assertion_fact({})
    assert unavailable.completeness == FactCompleteness.UNAVAILABLE
    assert unavailable.text is None
    assert render_assertion_display({}) == "这条记录缺少完整事实描述。"


def test_literal_text_is_not_interpreted_as_json_or_an_internal_value():
    row = _assertion(trait_name="communication.address.preferred", trait_value='["like"]', natural_summary="")
    assert render_assertion_fact(row).text == '用户希望被称为["like"]。'


@pytest.mark.parametrize(("addresses", "expected", "completeness"), [
    (["老师", "老板"], "用户不希望被称为老师、老板。", FactCompleteness.COMPLETE),
    (["like"], "用户不希望被称为like。", FactCompleteness.COMPLETE),
    ([], None, FactCompleteness.UNAVAILABLE),
])
def test_profile_producer_address_list_renders_as_facts(addresses, expected, completeness):
    from magi.user_profile.command_service import UserProfileCommandService

    service = UserProfileCommandService(unified_memory=None, query_service=None)
    [candidate] = service._build_assertion_candidates(
        user_id="local_user", updates={"disallowed_forms_of_address": addresses},
        evidence_event_ids=["profile-update"],
    )
    original_value = candidate["trait_value"]
    fact = render_assertion_fact(candidate, language="zh-CN")
    assert fact.text == expected
    assert fact.completeness == completeness
    assert candidate["trait_value"] == original_value
    assert candidate["natural_summary"] == ""


def test_controlled_state_value_keeps_subject_and_localized_meaning():
    assert render_assertion_display(_assertion(
        trait_family="stress", trait_name="stress", trait_value="high", natural_summary="", temporal_scope="recent",
    ), language="zh-CN") == "用户近期的压力水平是高。"


@pytest.mark.parametrize("stored_value", ["food:opaque", "opaque"])
@pytest.mark.parametrize(
    ("language", "scope", "expected", "unresolved"),
    [
        (
            "zh-CN",
            "stable",
            "根据多次活动推测，你可能关注「草莓」。",
            "根据多次活动推测，你可能关注「尚未解析的对象」。",
        ),
        (
            "zh-CN",
            "recent",
            "根据近期活动推测，你可能关注「草莓」。",
            "根据近期活动推测，你可能关注「尚未解析的对象」。",
        ),
        (
            "en",
            "stable",
            "Your repeated activity suggests you may be interested in 草莓.",
            "Your repeated activity suggests you may be interested in an unresolved object.",
        ),
    ],
)
def test_behavior_display_uses_catalog_target_not_rule_storage_strategy(
    stored_value, language, scope, expected, unresolved
):
    row = _assertion(
        temporal_scope=scope,
        inference_depth="topology_only",
        trait_value=stored_value,
        natural_summary=f"关注 {stored_value}",
    )
    assert render_assertion_display(row, language=language) == expected
    row["target_entity_name"] = None
    assert render_assertion_display(row, language=language) == unresolved

    assert "likes" not in render_assertion_display(row, language=language)


def test_free_text_mood_keeps_literal_editor_and_fact():
    row = {"entity_type": "user", "trait_name": "mood", "trait_family": "mood", "trait_value": "难过"}
    assert assertion_value_options(row) is None
    assert render_assertion_display(row, language="zh-CN") == "用户感到难过。"


def test_behavior_inference_preserves_named_third_party_subject():
    assert render_assertion_display(_assertion(
        inference_depth="topology_only", entity_type="person", entity_name="小李",
    ), language="zh-CN") == "根据多次活动推测，小李可能关注「草莓」。"


@pytest.mark.asyncio
async def test_assertion_list_and_count_find_catalog_names_without_summary(l2_store_with_schema):
    store = l2_store_with_schema
    from magi.core.sqlite import sqlite_connection_async
    async with sqlite_connection_async(store.db_path) as db:
        await db.executemany(
            "INSERT INTO entity_catalog (entity_id, canonical_name, entity_type, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            [("food:opaque", "草莓", "food", 1.0, 1.0), ("person:opaque", "小李", "person", 1.0, 1.0)],
        )
        await db.commit()
    assertion_id = await store.upsert_assertion_candidate({
        **_assertion(natural_summary="", trait_value="dislike", target_entity_id="food:opaque"),
        "entity_id": "person:opaque", "entity_type": "person", "confidence_score": 0.8,
        "evidence_events": ["evidence-display-search"], "volatility_index": 0.2,
        "inference_depth": "explicit", "validation_state": "stable",
        "first_inferred_at": 1.0, "last_validated_at": 1.0,
    })
    for query in ("草莓", "小李"):
        rows = await store.list_tom_assertions(query=query)
        assert [row["assertion_id"] for row in rows] == [assertion_id]
        assert await store.count_tom_assertions(query=query) == 1
        assert (await decorate_assertion_display(store.db_path, rows))[0]["display_text"] == "小李不喜欢草莓。"
    for query in ("芒果", "草%", "小_", "' OR 1=1 --"):
        assert await store.list_tom_assertions(query=query) == []
        assert await store.count_tom_assertions(query=query) == 0
