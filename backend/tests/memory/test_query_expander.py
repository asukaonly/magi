"""Validate expansion outcomes through the public path, including optional failures."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.llm.output_limit import OutputLimitReached
from magi.memory.hybrid_retrieval import query_expander
from magi.memory.hybrid_retrieval.query_expander import ExpansionResult, QueryExpander

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("missing_field", [None, "place"])
@pytest.mark.parametrize(
    "phrases,limit,expected",
    [
        ([" padded query ", "  another  "], 2, ("padded query", "another")),
        (["a", "b", "c", "d"], 2, ("a", "b")),
        (["a", "b", "c", "d"], 3, ("a", "b", "c")),
        (["a", "b", "c", "d", "e", "f"], 10, ("a", "b", "c", "d", "e")),
    ],
)
async def test_same_object_contract_for_both_expansion_paths(
    missing_field, phrases, limit, expected
):
    bridge = SimpleNamespace(chat=AsyncMock(return_value=json.dumps({"queries": phrases})))
    result = await QueryExpander(bridge, max_expansions=limit).expand(
        "what food do I like", missing_field=missing_field
    )
    assert result == ExpansionResult("success", expected)
    bridge.chat.assert_awaited_once()
    request = bridge.chat.await_args.kwargs
    assert request["messages"] == [{"role": "user", "content": "what food do I like"}]
    assert request["json_mode"] is True
    assert request["max_tokens"] == 256
    if missing_field:
        assert 'JSON object {"queries":' in request["system_prompt"]
        assert "as it might appear in a record" in request["system_prompt"]
        assert "Never guess the answer" in request["system_prompt"]
    else:
        assert '{"queries":[]}' in request["system_prompt"]
    assert "JSON array" not in request["system_prompt"]


async def test_single_missing_fact_variant_asks_only_for_record_wording():
    bridge = SimpleNamespace(chat=AsyncMock(return_value='{"queries":[]}'))
    result = await QueryExpander(bridge, max_expansions=1).expand("Where?", missing_field="place")
    prompt = bridge.chat.await_args.kwargs["system_prompt"]
    assert result.status == "empty"
    assert '{"queries":["..."]}' in prompt
    assert "First restate" not in prompt


@pytest.mark.parametrize("query", ["我在看什么？", "どこにいる？", "무엇을 보나요?"])
async def test_missing_detail_keeps_language_guidance_and_rejects_translation(query):
    bridge = SimpleNamespace(chat=AsyncMock(return_value='{"queries":["translated search"]}'))
    result = await QueryExpander(bridge).expand(query, missing_field="subject and detail")
    bridge.chat.assert_awaited_once()
    assert "Never translate" in bridge.chat.await_args.kwargs["system_prompt"]
    assert result == ExpansionResult("invalid_output")


@pytest.mark.parametrize(
    "response",
    [
        None,
        "invalid",
        '["bare array"]',
        '{"terms":["incorrect key"]}',
        'preface {"queries":["phrase"]}',
        '{"queries":["truncated"]',
        '{"queries":"string"}',
        '{"queries":["phrase",1]}',
        '{"queries":["phrase","  "]}',
        '{"queries":["phrase"],"answer":"guess"}',
        json.dumps({"queries": ["x" * 513]}),
    ],
)
async def test_invalid_output_does_not_authorize_a_partial_search(response):
    bridge = SimpleNamespace(chat=AsyncMock(return_value=response))
    assert await QueryExpander(bridge).expand("query") == ExpansionResult("invalid_output")
    bridge.chat.assert_awaited_once()


async def test_only_explicit_empty_is_a_valid_empty():
    bridge = SimpleNamespace(chat=AsyncMock(return_value='{"queries":[]}'))
    assert await QueryExpander(bridge).expand("query") == ExpansionResult("empty")


@pytest.mark.parametrize(
    "query,expansions,expected",
    [
        ("我刚刚在群里看到猫的图", ["cat photo", "猫 叫醒 图"], ["猫 叫醒 图"]),
        (
            "mixed 中文 and English",
            ["product 截图 ocr", "screenshot feature"],
            ["product 截图 ocr"],
        ),
        ("会議", ["meeting", "会議 記録"], ["会議 記録"]),
        ("ひらがな", ["writing", "かな ことば"], ["かな ことば"]),
        ("カタカナ", ["word", "カタカナ コトバ"], ["カタカナ コトバ"]),
        ("안녕하세요", ["hello", "한국어 기록"], ["한국어 기록"]),
        ("hello world", ["会议议程", "meeting agenda"], ["meeting agenda"]),
        ("café résumé", ["咖啡 记录", "coffee records"], ["coffee records"]),
        ("刚刚群里那只猫的梗", ["cat wake up photo", "funny cat sleeping picture"], []),
    ],
)
async def test_public_expansion_filters_script_changes_and_preserves_mixed_queries(
    query, expansions, expected
):
    bridge = SimpleNamespace(
        chat=AsyncMock(return_value=json.dumps({"queries": expansions}, ensure_ascii=False))
    )
    result = await QueryExpander(bridge).expand(query)
    assert result == ExpansionResult("success" if expected else "invalid_output", tuple(expected))
    bridge.chat.assert_awaited_once()


async def test_unavailable_or_blocked_call_is_skipped(monkeypatch):
    assert await QueryExpander(None).expand("query") == ExpansionResult("skipped")
    bridge = SimpleNamespace(chat=AsyncMock())
    monkeypatch.setattr(query_expander, "prepare_model_prompt", lambda *_: None)
    assert await QueryExpander(bridge).expand("query") == ExpansionResult("skipped")
    bridge.chat.assert_not_awaited()


@pytest.mark.parametrize(
    "failure,expected",
    [
        (OutputLimitReached(), "output_limit"),
        (TimeoutError(), "timeout"),
        (RuntimeError("private-response"), "error"),
        (None, "invalid_output"),
    ],
)
async def test_provider_failures_are_distinct_and_content_free(failure, expected, caplog):
    bridge = SimpleNamespace(chat=AsyncMock(return_value="private-response", side_effect=failure))
    with caplog.at_level("WARNING", logger=query_expander.logger.name):
        result = await QueryExpander(bridge).expand("private-query")
    assert result == ExpansionResult(expected)
    bridge.chat.assert_awaited_once()
    assert f"status={expected}" in caplog.text
    assert "private-response" not in caplog.text
    assert "private-query" not in caplog.text


async def test_cancellation_propagates():
    bridge = SimpleNamespace(chat=AsyncMock(side_effect=asyncio.CancelledError))
    with pytest.raises(asyncio.CancelledError):
        await QueryExpander(bridge).expand("query")
