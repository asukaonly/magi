"""Turn-level attention recall, restraint, and lifecycle regression tests."""

from __future__ import annotations

import pytest

from magi.memory.l0.attention import (
    AttentionActionType,
    AttentionEvidenceMode,
    AttentionKind,
    AttentionUpdateAction,
)
from magi.memory.l0.contracts import AttentionExchange
from magi.memory.l0.working_memory import L0WorkingMemoryStore


@pytest.fixture
async def store(tmp_path):
    memory = L0WorkingMemoryStore(checkpoint_db_path=str(tmp_path / "memory.db"))
    try:
        yield memory
    finally:
        await memory.shutdown()


def _add(turn: str, text: str, kind=AttentionKind.SITUATION, **options) -> AttentionUpdateAction:
    return AttentionUpdateAction(
        action=AttentionActionType.ADD,
        kind=kind,
        summary=text,
        source_turn_ids=(turn,),
        **options,
    )


async def _apply(store, revision, turn_id, *actions):
    result = await store.apply_attention_actions(
        session_id="s",
        user_id="owner",
        actions=actions,
        expected_revision=revision,
        last_processed_turn_id=turn_id,
        outcome_ids=(f"accepted-{revision}",),
    )
    assert result and result["revision"] == revision + 1
    return {item["summary"]: item["item_id"] for item in result["items"]}


async def _visible(store, query, *history):
    projected = await store.get_prompt_workbench_projection(
        "s", query=query, recent_exchanges=history
    )
    return [(item["summary"], item["status"]) for item in projected.attention_items]


async def test_fixed_history_full_dynamic_and_history_only(store):
    """Replay identical history. Measure prompt membership, never generated responses."""
    facts = [
        "用户提到这家早餐店是我和朋友合伙开的。",
        "用户提到店里有三个老顾客每天来喝豆浆。",
        "用户们为了要不要拆掉旧吧台吵过一架。",
        "用户提到店里那块招牌是我自己刷的漆。",
        "用户提到这半年每天五点起床，我有点受够了。",
        "用户提到搭档打算退出，我也想去外地住一阵。",
    ]
    await _apply(
        store,
        0,
        "5",
        *(_add(str(i), text, salience=0.85, confidence=0.95) for i, text in enumerate(facts)),
    )
    before = await store.get_attention_snapshot("s")
    turns = [
        ("今天终于把店转出去了。", "转出去了。那吧台和招牌，最后怎么算的？"),
        ("其实我也没有想象中那么开心。", "招牌你是留着了，还是跟着店一起给了？"),
        ("刚才有人来问，明天还有没有豆浆。", "怎么回的？"),
        ("那块招牌我还是准备留着。", ""),
    ]
    recent = []
    dynamic = []
    for i, (question, answer) in enumerate(turns):
        full = await _visible(store, "", *recent)
        assert full == [(fact, "active") for fact in facts]
        projected = await store.get_prompt_workbench_projection(
            "history-only",
            query=question,
            recent_exchanges=tuple(recent),
        )
        assert projected.attention_items == []
        dynamic.append(await _visible(store, question, *recent))
        recent = [AttentionExchange(f"turn-{i}", question, answer), *recent[:1]]
    assert dynamic == [
        [(facts[0], "background")],
        [],
        [(facts[1], "active")],
        [(facts[3], "active")],
    ]
    assert await store.get_attention_snapshot("s") == before


@pytest.mark.parametrize(
    "question", ["然后呢？", "它呢？", "What about it?", "Pour la suite ?", "其实我也没有想象中那么开心。"]
)
async def test_anaphora_respects_accepted_updates_and_recent_reply_cooldown(store, question):
    focus = "用户正准备修好旧相机"
    ids = await _apply(
        store,
        0,
        "1",
        _add("1", focus, AttentionKind.FOCUS),
        _add("old", "用户专程去船厂参加活动", salience=0.96),
    )
    # A checkpoint or a matching word in an unprocessed turn is not a source link.
    assert await _visible(store, question) == []
    one = AttentionExchange("2", "相机刚到。", "你想拆开看看吗？")
    assert await _visible(store, question, one) == []
    await _apply(
        store,
        1,
        "2",
        AttentionUpdateAction(
            action=AttentionActionType.REINFORCE,
            target_item_id=ids[focus],
            source_turn_ids=("2",),
        ),
    )
    assert await _visible(store, question, one) == [(focus, "background")]
    prior = AttentionExchange("1", "快递到了。", "旧相机也在里面吗？")
    assert await _visible(store, question, one, prior) == []
    assert await _visible(store, "相机的镜头怎么清理？", one, prior) == [(focus, "active")]
    # Topic changes must not promote the previous turn to active evidence.
    assert await _visible(store, "邻居一早又开始装修了。", one) == [(focus, "background")]
    assert await _visible(store, "邻居一早又开始装修了。", prior) == []
    await _apply(
        store,
        2,
        "3",
        AttentionUpdateAction(
            action=AttentionActionType.BACKGROUND,
            target_item_id=ids[focus],
            source_turn_ids=("3",),
        ),
    )
    assert await _visible(store, question, one) == []
    assert await _visible(store, "相机的镜头怎么清理？") == [(focus, "background")]
    await _apply(
        store,
        3,
        "4",
        AttentionUpdateAction(
            action=AttentionActionType.RESOLVE,
            target_item_id=ids[focus],
            source_turn_ids=("4",),
        ),
    )
    assert await _visible(store, "相机的镜头怎么清理？") == []


async def test_implicit_context_cannot_guess_between_topics_or_use_an_inference(store):
    await _apply(
        store, 0, "1", _add("1", "Camera repair in Portland", AttentionKind.FOCUS),
        _add("1", "Shipyard visit on Friday", AttentionKind.SITUATION),
    )
    prior = AttentionExchange("1", "Done with both.", "Sounds good.")
    assert await _visible(store, "What about it?", prior) == []
    assert await _visible(store, "The shipyard?", prior) == [("Shipyard visit on Friday", "active")]
    await _apply(
        store, 1, "2", _add("2", "Maybe a bicycle rental", AttentionKind.FOCUS,
                            evidence_mode=AttentionEvidenceMode.INFERRED, confidence=0.9),
    )
    assert await _visible(store, "What about it?", AttentionExchange("2", "Possibly.", "OK.")) == []


async def test_constraints_trust_and_exact_linked_keys_survive_reranking(store):
    rule = "Keep all paths relative."
    linked = "Unfinished repair work"
    await _apply(
        store,
        0,
        "1",
        _add("a", rule, AttentionKind.CONSTRAINT),
        _add("b", linked, AttentionKind.OPEN_LOOP, task_id="task:418"),
        _add("c", "The bakery makes cakes", confidence=0.4),
        _add("d", "The bakery closed", salience=0.1),
        _add("e", "The bakery moved", confidence=0.6, evidence_mode=AttentionEvidenceMode.INFERRED),
    )
    assert await _visible(store, "What about the bakery on task:222?") == [(rule, "active")]
    assert await _visible(store, "How is task:418?") == [(rule, "active"), (linked, "active")]
    assert await _visible(store, "How are the repairs going?") == [
        (rule, "active"),
        (linked, "active"),
    ]
    await store.forget_attention_items({"b"})
    assert await _visible(store, "How is task:418?") == [(rule, "active")]


async def test_repeated_shared_topic_yields_to_the_new_detail_but_can_be_reopened(store):
    sign = "The cafe sign was hand painted."
    coffee = "The cafe served coffee before dawn."
    await _apply(store, 0, "0", _add("0", sign), _add("1", coffee))
    history = AttentionExchange("1", "It sold.", "What happened to the cafe sign?")
    assert await _visible(store, "I miss the cafe coffee.", history) == [(coffee, "active")]
    assert await _visible(store, "I kept the sign.", history) == [(sign, "active")]
    assert await _visible(store, "I miss the coffee and the sign.", history) == [
        (sign, "active"),
        (coffee, "active"),
    ]
