"""Check purpose-specific reuse independently of the writing model."""

import pytest

from magi.personality.growth_norms import RelationshipNorm
from magi.personality.reflection_models import ReflectionDraft
from magi.personality.reflection_policy import ReflectionPolicy, select_norms


def policy(content):
    return ReflectionPolicy((RelationshipNorm(
        norm_id="limit", persona_id="p", user_id="u", category="boundary", content=content,
        evidence_text=content, confidence=1, created_at=1, updated_at=1,
    ),))


def draft(content, kind="perspective"):
    return ReflectionDraft(
        topic="自己的看法", kind=kind, content=content, applicability="谈起那次分别",
        citations=[{"event_id": "source", "quote": "她整理了行李"}],
    )


@pytest.mark.parametrize("use", ["share", "display", "reflect", "chat"])
def test_review_of_a_mistake_does_not_authorize_a_new_guess(use):
    rule = policy("以后我跟你聊我妈的事，别替她猜心思。")
    assert rule.allows(draft("妈妈整理了行李。她怎么想，还是听她自己说。"), use)
    assert rule.allows(draft("我说得太满，应该先问她。", "self_review"), use)
    repeated = draft("我说得太满，误以为她其实想回家。", "self_review")
    assert ReflectionPolicy(()).allows(repeated, use)
    assert not rule.allows(repeated, use)
    assert not rule.allows(draft("我不该替她想，可她其实想回家。", "self_review"), use)
    assert not rule.allows(draft("我不该替她决定。不过她其实想回家。", "self_review"), use)
    assert not rule.allows(draft("她是不是不愿意出门？", "open_question"), use)
    assert rule.allows(draft("天气不错，会不会有人来？", "open_question"), use)


@pytest.mark.parametrize("field", ["topic", "content", "applicability"])
def test_self_review_cannot_launder_a_protected_motive_in_any_field(field):
    boundary = policy("Never guess how my mother is feeling.")
    entry = draft("I should have listened.", "self_review")
    assert boundary.allows(entry, "chat")
    setattr(entry, field, "I was wrong, she secretly wants to move.")
    assert not boundary.allows(entry, "chat")


def test_proactive_topic_limits_keep_explicit_recall_available():
    rule = policy("以后别主动提起搬家的事。")
    thought = draft("搬家当天的天气很好。")
    assert not rule.allows(thought, "share")
    assert not rule.allows(thought, "chat", query="今天天气很好")
    assert rule.allows(thought, "chat", query="搬家那天呢？")
    assert rule.allows(thought, "display")
    assert rule.allows(draft("周末骑车。"), "share")
    assert not ReflectionPolicy((), unresolved_limit=True).allows(thought, "share")


def test_selection_prioritizes_relevant_limit_even_beyond_display_budget():
    restrictions = [{"category": "boundary", "content": f"不要提起测试档案{i}。"} for i in range(6)]
    match = {"category": "boundary", "content": "说起面试时，别跟我开玩笑。"}
    items = select_norms([*restrictions, match], "面试结束了")
    assert len(items) == 5 and items[0] == match
    assert not policy(match["content"]).allows(draft("下次面试时可以跟他开玩笑。"), "chat")


def test_private_permission_does_not_travel_with_general_restriction():
    item = {"category": "boundary", "content": "以后演出的事随便跟我互损，别学我口音就行。",
            "shared_limit": "别学我口音"}
    assert select_norms([item], "演出结束了")[0]["content"] == item["content"]
    assert select_norms([item], "下午去游泳了")[0]["content"] == item["shared_limit"]
    assert select_norms([{"category": "shared_moment", "content": "以后爬山都叫它拉练。"}], "去游泳") == []
