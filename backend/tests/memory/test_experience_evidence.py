"""Check author attribution and full authorization independent of result size."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope
from magi.memory.retrieval_projection_findings import _project_experiences
from magi.memory.tool_context_layers import compact_experiences
from magi.memory.tool_context_rendering import _render_experiences


def test_correction_survives_tool_window_without_narrative_confidence():
    items = [dict(user_label="京都", magi_interpretation="开心旅游", user_note="去出差",
                  narrative_score=0.92, source_event_ids=["e"])]
    finding = _project_experiences(items)[0]
    assert "去出差" in finding["statement"] and "开心旅游" not in str(finding)
    assert "confidence" not in finding and finding["ranking"]["narrative_score"] == 0.92
    text = _render_experiences(compact_experiences(items, max_items=1, max_text_chars=40))
    assert "去出差" in text and "开心旅游" not in text


@pytest.mark.asyncio
async def test_full_governance_checks_every_leaf_even_beyond_page(monkeypatch):
    from magi.memory import recall_events
    monkeypatch.setattr(recall_events, "decide_l1_correction_evidence", AsyncMock(
        return_value=SimpleNamespace(drop_all=False, blocked_event_ids=set())))
    events = {str(i): dict(event_id=str(i), account="A", user_id="u",
                           l1_retrieval_scope="fact_authoritative") for i in range(501)}
    memory = SimpleNamespace(l1=SimpleNamespace(fetch_events=AsyncMock(side_effect=lambda ids: [events[k] for k in ids])))
    payload = RetrievalPayload(l1_events=list(events.values())[:5], l2_experiences=[{"source_event_ids":list(events)}])
    request = RetrievalQuery(query="demo", user_id="u", is_local_llm=True)
    scope = RetainedSourceScope(("A",), lambda row: row["account"]=="A")
    visible = await scope.restrict_verified(payload, memory=memory, request=request)
    assert visible.l2_experiences == payload.l2_experiences and len(visible.l1_events) == 5
    events["500"]["account"] = "B"
    assert not (await scope.restrict_verified(payload, memory=memory, request=request)).l2_experiences
