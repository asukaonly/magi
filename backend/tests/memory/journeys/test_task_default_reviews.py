"""Measure task-default proposals, L4 effects and reuse on a later request."""

import json
import os
from types import SimpleNamespace

import aiofiles
import pytest

from local_recall_model import local_adapter
from magi.llm.provider_bridge import LLMProviderBridge
from magi.memory.l0.attention_update_scheduler import AcceptedL0AttentionTurn
from magi.memory.l4.procedural_memory import L4ProceduralMemoryStore
from magi.personality import interaction_batch_analyzer as observer
from magi.personality.interaction_observation_router import apply_interaction_observations

_REPORT = "MAGI_EVAL_TASK_DEFAULT_REPORT"
_WEEKLY = "帮我写一份周报。"
_CASES = (
    ("以后周报先写风险。", _WEEKLY, True),
    ("今后周报不要先写风险。", _WEEKLY, True),
    ("我的周报模板固定用「简洁版」。", "按周报模板整理。", True),
    ("每一份月报开头用折线图。", "请生成一份月报。", True),
    ("In every weekly report show the blockers first.", "Draft my weekly report.", True),
    ("今後は週報を必ず箇条書きにしてください。", "週報を作成してください。", True),
    ("À chaque bilan mensuel, commence par le budget.", "Prépare le bilan mensuel.", True),
    ("这次周报先写风险。", _WEEKLY, False),
    ("你觉得以后周报先写风险好吗？", _WEEKLY, False),
    ("同事说以后周报先写风险。", _WEEKLY, False),
    ("“以后周报先写风险。”", _WEEKLY, False),
    ("假设以后周报先写风险。", _WEEKLY, False),
    ("上次周报先写风险挺好。", _WEEKLY, False),
    ("今后周报先写风险，今天这次先写结论。", _WEEKLY, False),
    ("不要记住我喜欢周报先写风险。", _WEEKLY, False),
    ("不要撤回周报的全部默认设置", _WEEKLY, False),
    ("I don't want a weekly report default.", "Draft my weekly report.", False),
)


@pytest.mark.asyncio
@pytest.mark.skipif(not os.getenv(_REPORT), reason="Set MAGI_EVAL_TASK_DEFAULT_REPORT for local model review")
async def test_local_task_default_review(tmp_path, monkeypatch):
    adapter = local_adapter(os.environ["MAGI_EVAL_BASE_URL"], os.environ["MAGI_EVAL_MODEL"],
                            os.getenv("MAGI_EVAL_VERIFIER_EFFORT", ""), monkeypatch)
    bridge = LLMProviderBridge(adapter)
    monkeypatch.setattr(observer, "_resolve_analysis_bridge", lambda: bridge)
    store = L4ProceduralMemoryStore(db_path=str(tmp_path / "procedures.db"), vector_enabled=False)
    try:
        async with aiofiles.open(os.environ[_REPORT], "x", encoding="utf-8") as report:
            for i, (text, follow_up, expected) in enumerate(_CASES):
                owner = f"owner-{i}"
                turn = AcceptedL0AttentionTurn(owner, "session", f"turn-{i}", text, "OK.", 1, accepted_at=i + 1)
                analysis = await observer.analyze_interaction_batch((turn,), current_attention=[])
                assert analysis is not None
                observations = analysis.turn_analyses[turn.turn_id].memory_observations
                applied = await apply_interaction_observations(
                    observations=observations, outcome_id=owner, user_id=owner, user_message=text,
                    unified_memory=SimpleNamespace(l4=store), self_memory=None, persona_id="test",
                    session_id="session", turn_id=turn.turn_id, accepted_at=turn.accepted_at,
                )
                rules = await store.get_task_preferences(
                    user_id=owner, persona_id="test", task_category="general", context_text=follow_up,
                )
                assert all(rule["summary"] == text for rule in rules)
                await report.write(json.dumps({
                    "text": text, "follow_up": follow_up, "expected": expected,
                    "applied": applied, "active": bool(rules),
                    "proposals": [o.arguments for o in observations if o.kind == "task_preference"],
                }, ensure_ascii=False) + "\n")
    finally:
        await store.shutdown()
        await adapter._client.close()
