"""Only the reply model applies an admitted timing condition to the conversation."""

import pytest

from magi.personality.reflection_policy import select_norms
from magi.personality.response_timing import waits_for_advice_request

VENT = "以后聊到工作上的糟心事，先陪我吐槽一句，等我问再给建议。"
EN = "When I vent about school, listen first, only give me advice when I ask."


@pytest.mark.parametrize("category", ["style", "boundary"])
def test_order_is_independent_of_observer_label_and_resets_on_the_next_turn(category):
    original = {"category": category, "content": VENT}
    rows = [dict(original)]
    before = select_norms(rows, "老板问我周末能不能加班，说不行又怕他记仇。")
    assert before == [original]
    assert select_norms(rows, "那我这次该怎么回他？") == before
    assert select_norms(rows, "愣是不知道怎么回。") == before
    assert rows == [original]


@pytest.mark.parametrize(("rule", "question"), [
    (VENT, "别吐槽，直接帮我写一句催日期的微信。"),
    (VENT, "好了，给我一句能发给客户的话吧，别把锅甩给研发。"),
    ("聊起家事，先听我说，等我开口再出主意。", "那你有什么建议？"),
    ("等我问再支招", "给我点意见"),
    (EN, "Could you draft a message?"),
    (EN, "What should I do?"),
])
def test_direct_request_keeps_the_condition_for_the_model(rule, question):
    norm = {"category": "style", "content": rule}
    assert select_norms([dict(norm)], question) == [norm]


@pytest.mark.parametrize("query", [
    "同事问我，怎么回甲方，我都没说话。",
    "大伙都说让我自己想办法，我真不知道该怎么办。",
    "我没在问怎么办。",
    "她说「帮我写一段话」。",
    "先别帮我写回复。",
    "怎么回事，又来。",
    "I don't know what I should do.",
    'She asked, "What should I do?"',
])
def test_quoted_implicit_and_rejected_help_are_not_direct_requests(query):
    norm = {"category": "style", "content": VENT}
    assert select_norms([dict(norm)], query) == [norm]


@pytest.mark.parametrize("rule", [
    "我讲自己的糗事时，别跟着别人一起损我。",
    "以后说起家里，别提我的病史，等我问再给建议。",
    "Never mention my family. Only give me advice when I ask.",
    "我不想被人叫老师，等我问再给建议。",
    "说起面试时，别跟我开玩笑。",
])
def test_independent_limits_remain_intact(rule):
    assert not waits_for_advice_request(rule)
    norm = {"category": "boundary", "content": rule}
    assert select_norms([norm], "What should I do about my family?") == [norm]
