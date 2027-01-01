"""Check relationship scope, version ordering, and forgetting through the live observer route."""

from datetime import datetime

import pytest
import pytest_asyncio

from _shared.sqlite_privacy import assert_sqlite_fragment_absent
from magi.personality.loader import PersonalityConfig
from magi.personality.growth_norms import effective_relationship_norms
from magi.personality.interaction_analyzer import InteractionObservation
from magi.personality.interaction_observation_router import apply_interaction_observations
from magi.personality.relationship_boundaries import is_proactive_limit
from magi.personality.self_memory import SelfMemory
from magi.utils.runtime import RuntimePaths


@pytest_asyncio.fixture
async def memory(tmp_path, monkeypatch, ensure_db_schema):
    paths = RuntimePaths(base_dir=tmp_path)
    ensure_db_schema("emotional", paths.emotional_db_path)
    ensure_db_schema("growth_memory", paths.growth_db_path)
    monkeypatch.setattr("magi.personality.self_memory.get_runtime_paths", lambda: paths)
    service = SelfMemory("seven", persona_id="p", personality_config=PersonalityConfig(name="七号"))
    await service.init()
    return service


async def say(memory, text, at, *, source=None, outcome=None, persona="p", session="s", category="boundary", duration="ongoing"):
    source = source or str(at)
    return await apply_interaction_observations(
        observations=[InteractionObservation("persona_relationship_signal", dict(
            signal_type="shared_norm", category=category, duration=duration, evidence_text=text, confidence=0.98,
        ))],
        outcome_id=outcome or source, user_id="u", user_message=text, unified_memory=None, self_memory=memory,
        persona_id=persona, session_id=session, turn_id=f"turn-{source}",
        source_event_ids=(f"event-{source}",), accepted_at=at,
    )


async def read(memory, at, *, persona="p", session="s", uid="u"):
    return [norm["content"] for norm in await memory.list_relationship_norms(
        uid, persona_id=persona, session_id=session, now=at,
    )]


@pytest.mark.asyncio
async def test_dated_limit_survives_new_session_until_original_midnight_and_one_reply_never_persists(memory):
    midnight = datetime(2026, 12, 22).timestamp()
    at = midnight - 100
    assert await say(memory, "今天别主动找我。", at, duration="today")
    assert await say(memory, "最近别闹。", at + 1, duration="session")
    assert await say(memory, "这次聊天别提工作。", at + 2, duration="session")
    assert not await say(memory, "就这一次，别给建议。", at + 3, duration="once")
    assert await read(memory, at + 5) == ["这次聊天别提工作。", "最近别闹。", "今天别主动找我。"]
    assert await read(memory, at + 5, session="another") == ["今天别主动找我。"]
    assert await read(memory, at + 5, session="") == ["今天别主动找我。"]
    assert await read(memory, midnight, session="") == []
    assert await read(memory, at + 5, persona="q") == []
    assert await read(memory, midnight + 7 * 86400) == []


@pytest.mark.asyncio
async def test_personal_limit_crosses_persona_without_sharing_invitation_or_backstory(memory):
    text = "以后开会的事随便跟我互损，别学我结巴就行。"
    private = "以后我跟你聊我爸的事，别替他猜心思，想知道的我可以自己去问。"
    all_limit = "以后所有人格都不要主动提工资。"
    assert await say(memory, text, 100)
    assert await say(memory, private, 101)
    assert await say(memory, all_limit, 102)
    assert await say(memory, "我俩以后只要说到鸭总罢工，就按劳资纠纷算。", 103, category="shared_moment")
    assert await read(memory, 104, persona="q") == ["不要主动提工资", "别学我结巴"]
    assert not await read(memory, 104, uid="v")
    assert private in await read(memory, 104)
    assert await memory.list_relationship_norms("u", persona_id="q") == []
    norms = await effective_relationship_norms(memory._growth_engine.db_path, user_id="u", persona_id="q", now=104)
    assert all(not n.evidence_text and n.persona_id == "q" for n in norms)
    assert len(norms[1].source_groups) == 1
    assert {"turn-100", "event-100"}.issubset(norms[1].source_groups[0])
    assert await memory._growth_engine.forget_norm_sources(("turn-100",)) == 1
    assert await read(memory, 104, persona="q") == ["不要主动提工资"]
    assert_sqlite_fragment_absent(memory._growth_engine.db_path, "别学我结巴")


@pytest.mark.asyncio
async def test_temporary_exact_change_and_narrow_exception_leave_unrelated_rule_in_place(memory):
    old = "以后别拿开会开玩笑。"
    exception = "吐槽老板倒是没关系。"
    at = datetime(2026, 12, 21, 20).timestamp()
    assert await say(memory, old, at)
    assert await say(memory, exception, at + 1)
    assert not await say(memory, "哈哈哈哈", at + 2, duration="once")
    assert await read(memory, at + 3) == [exception, old]
    assert await say(memory, "今天可以拿开会开玩笑。", at + 4, duration="today")
    assert await read(memory, at + 5) == ["今天可以拿开会开玩笑。", exception]
    assert await read(memory, at + 86400) == [exception, old]


@pytest.mark.asyncio
async def test_exact_change_withdrawal_and_older_replay_do_not_restore_permissions(memory):
    old, limit = "以后可以提我的工作。", "以后别提我的工作。"
    assert await say(memory, old, 50)
    assert await say(memory, limit, 90)
    assert not await say(memory, old, 80)
    assert not await say(memory, "撤销之前的约定：" + old, 95)
    assert not await say(memory, old, 100, source="50", outcome="new-batch")
    assert await read(memory, 101) == [limit]
    assert await memory._growth_engine.forget_norm_sources(("event-90",)) == 1
    assert not await read(memory, 101)
    assert not await say(memory, limit, 110, source="90", outcome="replay-deleted")
    assert await say(memory, limit, 111)
    assert await say(memory, "撤销之前的约定：以后别提我的工作。", 112)
    assert await read(memory, 113) == []
    assert not await say(memory, limit, 110)
    assert await say(memory, old, 114)
    assert await read(memory, 115) == [old]


@pytest.mark.asyncio
async def test_manual_delete_blocks_old_turn_even_with_new_outcome_id_but_allows_new_consent(memory):
    text = "以后别拿我的口音开玩笑。"
    at = datetime.now().timestamp()
    assert await say(memory, text, at)
    assert await say(memory, text, at + 1)
    assert await say(memory, "以后聊天不要复读。", at + 2)
    row = (await memory.list_relationship_norms("u"))[-1]
    assert not await memory.delete_relationship_norm("different", row["norm_id"])
    assert await memory.delete_relationship_norm("u", row["norm_id"])
    assert not await say(memory, text, at + 3, source=str(at), outcome="out-replay")
    assert not await say(memory, text, at - 100, source="late", outcome="out-late")
    assert await read(memory, at + 4) == ["以后聊天不要复读。"]
    assert await say(memory, text, at + 5)
    assert not await memory.delete_relationship_norm("u", row["norm_id"])
    assert text in await read(memory, at + 6)


@pytest.mark.asyncio
async def test_independent_confirmations_retained_and_projected_with_current_policy(memory):
    first, second = "以后别学我口音。", "今后别学我口音。"
    assert await say(memory, first, 25)
    assert await say(memory, second, 30)
    assert await read(memory, 35) == [second]
    assert await memory._growth_engine.forget_norm_sources(("event-30",)) == 1
    assert await read(memory, 35) == [first]
    assert await read(memory, 35, persona="q") == ["别学我口音"]
    await memory.clear_learned_state()
    assert not await read(memory, 35, persona="q")
    assert await say(memory, second, 30)


@pytest.mark.parametrize("text", [
    "今天别主动找我。", "以后别主动提那件事。", "不要提醒我。", "Please don't bring up my job.",
])
def test_proactive_limits_are_explicit(text):
    assert is_proactive_limit(text)
    assert not is_proactive_limit("以后我跟你聊我爸的事，别替他猜心思。")


@pytest.mark.asyncio
async def test_global_projection_rejects_mixed_and_conditional_private_details(memory):
    for i, text in enumerate((
        "如果我开会出糗，以后别学我口音。",
        "以后所有人格都不要提我公司，只有我和你知道这件事。",
        "以后我俩可以互损，别学我口音。",
        "以后所有人格都可以跟我开玩笑。",
    )):
        assert await say(memory, text, 5 + i)
    assert not await read(memory, 20, persona="other")


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,task", [("worker_update", None), ("user_message", "job")])
async def test_worker_update_cannot_authorize_observations(memory, kind, task):
    from unittest.mock import AsyncMock
    from magi.agent.post_turn_batch import PostTurnBatchProcessor
    from magi.agent.post_turn_outcomes import AcceptedConversationOutcome

    text = "以后可以提我的工作。"
    processor = PostTurnBatchProcessor(
        unified_memory=None, self_memory=memory, outbox=AsyncMock(), outcomes={},
        session_guard=AsyncMock(), memory_epoch_matches=lambda _: True,
        outcome_is_revoked=lambda _: False, attention=AsyncMock(), verify_exchange=None,
    )
    outcome = AcceptedConversationOutcome(
        outcome_id="worker", user_id="u", user_message=text, assistant_response="ok", epoch=1,
        incoming_fact_kind=kind, task_id=task, execution_mode="agent_run", session_id="s",
        source_turn_id="turn", persona_id="p", accepted_at=100,
    )
    item = InteractionObservation("persona_relationship_signal", dict(
        signal_type="shared_norm", category="boundary", duration="ongoing", evidence_text=text, confidence=0.9,
    ))
    trust = InteractionObservation("persona_relationship_signal", dict(
        signal_type="trust_delta", trust_delta=0.1, evidence_text=text, confidence=0.9,
    ))
    assert not await processor._apply_memory_observations(outcome, [item, trust], lease=AsyncMock())
    assert not await read(memory, 101)


@pytest.mark.asyncio
async def test_upgrade_keeps_existing_norm_private_and_editable(tmp_path):
    import json
    import sqlite3
    from alembic import command
    from magi.db.runner import MIGRATION_TARGETS, _build_config
    from magi.personality.growth_memory import GrowthMemoryEngine

    path = tmp_path / "growth.db"
    config = _build_config(next(t for t in MIGRATION_TARGETS if t.name == "growth_memory"), path)
    command.upgrade(config, "v1")
    text = "以后别学我口音。"
    evidence = [{"content": text, "quote": text, "category": "boundary", "refs": ["evt"], "score": 0.9, "at": 50}]
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO relationship_norms VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("old", "p", "u", "boundary", text, text, 0.9, json.dumps(evidence), 50, 50),
        )
    command.upgrade(config, "head")
    growth = GrowthMemoryEngine(str(path), persona_id="p")
    assert (await growth.list_norms("u"))[0].norm_id == "old"
    assert not await effective_relationship_norms(path, user_id="u", persona_id="q")
    await growth.upsert_norm(user_id="u", category="boundary", content="现在可以学我口音了。", now=100)
    assert [n.content for n in await growth.list_norms("u")] == ["现在可以学我口音了。"]


@pytest.mark.asyncio
async def test_private_feedback_cannot_back_an_independent_portable_confirmation(memory):
    engine = memory._growth_engine
    text = "以后别拿我的口音开玩笑。"
    at = datetime.now().timestamp() - 20
    await engine.upsert_norm(
        user_id="u", category="boundary", content=text, evidence_text=text,
        source_session_id="s", source_turn_id="turn-private", source_event_ids=["private-user"],
        now=at, private_only=True,
    )
    assert not await read(memory, at + 1, persona="q")
    assert await say(memory, text, at + 2, source="public")
    own = await effective_relationship_norms(
        engine.db_path, user_id="u", persona_id="p", session_id="s",
    )
    other = await effective_relationship_norms(
        engine.db_path, user_id="u", persona_id="q", session_id="s",
    )
    assert len(own[0].source_groups) == 2
    assert [group[0] for group in other[0].source_groups] == ["turn-public"]
    assert await engine.forget_norm_sources(["event-public"]) == 1
    assert not await read(memory, at + 3, persona="q")
    assert await read(memory, at + 3) == [text]
