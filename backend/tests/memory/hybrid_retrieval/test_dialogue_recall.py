"""Dialogue is evidence of the exchange, not proof of its premise."""
from _shared.memory_events import projected_event
import pytest

from magi.events.events import EventTypes
from magi.memory.evidence.recall import (
    is_conversation_only,
    is_echo_finding,
    select_evidence,
)
from magi.memory.hybrid_retrieval.models import RetrievalConfig, RetrievalQuery
from magi.memory.retrieval_projection import project_historical_recall
from magi.memory.hybrid_retrieval.service import HybridRetrievalService


@pytest.mark.parametrize("mode", ["event_stream", "exact_fact", "episode_recall", "experience_recall", None])
async def test_fact_recall_and_question_history_have_distinct_authority(historical_memory, mode):
    question = "我记得南栖岛改线了，冬季从哪里坐船？"
    for index, text in enumerate(["南栖岛冬季轮渡从青鹭码头出发。", question, "请查一下我记录里的南栖岛冬季轮渡信息"]):
        event = projected_event(
            event_type=EventTypes.USER_MESSAGE, source='chat', author_type="user", content=text,
            user_id='u1', session_id='history', event_id=f'island-{index}',
            timestamp=1700000200.0 + index,
        )
        await historical_memory.l1.store(event)
    service = HybridRetrievalService(historical_memory, config=RetrievalConfig(intent_decider_llm_enabled=False))

    async def search(query, **extra):
        request = RetrievalQuery(query=query, query_mode=mode, user_id="u1", for_finding_projection=True, **extra)
        result = await service.query(request)
        if extra:
            projected = project_historical_recall(payload=result, request=request)
            assert any(row["statement"] == question for row in projected.findings)
        return [event["event_id"] for event in result.l1_events if event["event_id"].startswith("island-")]

    assert "island-0" in await search("南栖岛 冬季 坐船")
    assert "island-1" in await search("我之前怎么问南栖岛冬季轮渡的？", include_conversation=True)
    assert "island-2" in await search("南栖岛", include_conversation=True)
    request = RetrievalQuery(
        query="我上次在南栖岛从哪里坐船？", user_id="u1", query_mode=mode, for_finding_projection=True,
    )
    result = await service.query(request)
    assert "dialogue_target" not in result.trace
    assert any(row["event_id"] == "island-0" for row in result.l1_events)
    assert all(row["l1_retrieval_scope"] == "review_required" for row in result.l1_events)
    recall = project_historical_recall(payload=result, request=request)
    assert recall.insufficient_evidence
    assert recall.fact_limit == "unreviewed_fact"


def test_preserve_the_full_message_and_intersect_its_stored_restrictions():
    mixed = {
        "author_type": "user", "source": "chat", "evidence_class": "user_utterance",
        "content": "我上周搬去了南京，还记得是哪天吗？是朋友的原话。",
    }
    restricted = {**mixed, "l1_retrieval_scope": "conversation_only"}
    assert is_conversation_only(restricted)
    assert select_evidence([mixed, restricted], include_conversation=False) == [mixed]
    assert select_evidence([restricted], include_conversation=True) == [restricted]
    assert mixed["content"] == "我上周搬去了南京，还记得是哪天吗？是朋友的原话。"


@pytest.mark.parametrize("text", [
    "“我上次问过什么？" + "记录" * 600 + "”",
    "“\n我上次问过什么？\n”",
    "`我上次问过什么？`",
    "《我上次问过什么？》",
    "“你当时是怎么回答我的？\n谢谢”",
    "`你当时是怎么回答我的？`",
])
def test_literal_questions_do_not_request_access_to_dialogue(text):
    query = "帮我翻译" + text
    from magi.memory.hybrid_retrieval.recall_shape import dialogue_target

    for target in ("exchange", "reply"):
        cue = text[1:-1].strip()
        assert dialogue_target({"dialogue": {"target": target, "request": cue}}, query) is None


async def test_retrieval_timing_is_scoped_and_never_includes_terms(historical_memory):
    import asyncio

    service = HybridRetrievalService(historical_memory)
    left, right = await asyncio.gather(*(
        service.query(RetrievalQuery(query=query, user_id="u1")) for query in ("needle-one", "needle-two")
    ))
    for result in [left, right]:
        timings = result.trace["timing_ms"]
        assert {"total", "intent", "bm25", "vector", "plans", "archive", "fusion", "grounding"} <= set(timings)
        assert all(value >= 0 for value in timings.values()) and "needle" not in str(timings)
    assert left.trace["timing_ms"] is not right.trace["timing_ms"]


class TestIsEchoFinding:
    def test_repeated_query_does_not_erase_a_near_identical_correction(self):
        finding = {"kind": "event", "source_layer": "L1", "evidence_class": "user_utterance"}
        question = "我选周末市集的南门"
        assert is_echo_finding({**finding, "statement": question}, question)
        assert not is_echo_finding({**finding, "statement": "我没选周末市集的南门"}, question)

    @pytest.mark.parametrize(
        "case_query,case_finding_kind,case_layer,case_finding_text",
        [
            pytest.param(
                "我喜欢什么音乐", "event", "L1", "Chrome 浏览了某网站", id="not_echo_different_content"
            ),
            pytest.param("我喜欢什么音乐", "relationship", "L2", "我喜欢什么音乐", id="not_echo_l2"),
            pytest.param("", "event", "L1", "hello", id="empty_query"),
        ],
    )
    def test_non_echo_findings_preserve_layer_and_query_distinctions(
        self, case_query, case_finding_kind, case_layer, case_finding_text
    ):
        assert not is_echo_finding(
            {"evidence_class": "user_utterance", "kind": case_finding_kind, "source_layer": case_layer, "statement": case_finding_text},
            case_query,
        )
