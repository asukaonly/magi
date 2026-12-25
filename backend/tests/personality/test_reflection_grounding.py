"""Speaker provenance checks for generated and persisted thoughts."""

import json

import pytest

from magi.personality.reflection_grounding import has_grounded_authorship, review_payload
from magi.personality.reflection_models import ReflectionDraft


def _draft(content, *quotes, kind="perspective"):
    return ReflectionDraft(
        kind=kind,
        topic="Conversation",
        content=content,
        applicability="When talking about this",
        citations=[{"event_id": key, "quote": quote} for key, quote in quotes],
    )


@pytest.fixture
def events():
    return {
        "user": {"source": "chat", "author_type": "user", "content": "他把凳子搬到门口了。希望热闹一点。"},
        "other": {"source": "chat", "author_type": "user", "content": "他说那我俩就坐那儿晒太阳呗。"},
        "reply": {"source": "chat", "author_type": "assistant", "content": "他肯定回你一句，‘那我还落个清静。’"},
    }


@pytest.mark.parametrize("kind", ["perspective", "open_question"])
def test_reply_alone_cannot_supply_external_premises(events, kind):
    thought = _draft("用户说这是她最开心的几秒。", ("reply", "他肯定回你一句"), kind=kind)
    assert not has_grounded_authorship(thought, events)


@pytest.mark.parametrize("content", [
    "我爸嘴上说清静，可把凳子搬到门口，就是盼着有人路过。",
    "他说“那我还落个清静”。",
    "Their neighbour said ‘It was too late’.",
])
def test_true_citations_cannot_launder_invented_speech(events, content):
    thought = _draft(content, ("user", "他把凳子搬到门口了"), ("other", "我俩就坐那儿晒太阳呗"))
    assert not has_grounded_authorship(thought, events)


def test_real_user_quote_and_review_of_own_mistake_remain_eligible(events):
    thought = _draft("他说“那我俩就坐那儿晒太阳呗”。", ("other", "那我俩就坐那儿晒太阳呗"))
    assert has_grounded_authorship(thought, events)
    review = _draft("我说得太肯定了，不该替人猜。", ("reply", "他肯定回你一句"), kind="self_review")
    assert has_grounded_authorship(review, events)
    review.content = "用户说他把凳子搬到了门口。"
    assert not has_grounded_authorship(review, events)


def test_uncited_words_and_other_thoughts_are_not_review_evidence(events):
    one = _draft("我猜错了。", ("reply", "他肯定回你一句"), kind="self_review")
    two = _draft("两个人坐着也好。", ("other", "我俩就坐那儿晒太阳呗"))
    payload = review_payload([one, two], events)
    assert "清静" not in payload and "凳子" not in payload
    thoughts = json.loads(payload)["thoughts"]
    assert thoughts[0]["citations"] == [
        {"event_id": "reply", "author": "assistant", "quote": "他肯定回你一句", "source": "chat"}
    ]
    assert thoughts[1]["citations"] == [
        {"event_id": "other", "author": "user", "quote": "我俩就坐那儿晒太阳呗", "source": "chat"}
    ]


def test_incomplete_or_changed_citation_fails_closed_on_read(events):
    thought = _draft("聊得不错。", ("user", "希望热闹一点"))
    assert not has_grounded_authorship(thought, {})
    events["user"]["content"] = " " * 1800 + "希望热闹一点"
    assert not has_grounded_authorship(thought, events)
