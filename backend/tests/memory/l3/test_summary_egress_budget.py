"""Verify cloud privacy skips leave eager generation capacity for eligible work."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.memory_model_transport import summary_transport
from magi.memory.l2.experiences.summary_generation import generate_missing_experience_summaries
from magi.memory.l3.summary_store import L3SummaryStore


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["episode", "experience"])
async def test_private_groups_and_private_evidence_leave_budget_for_next_summary(tmp_path, kind):
    keys = ["private-group", "private-evidence", "public"]

    async def group(**identifiers):
        key = next(iter(identifiers.values()))
        return {
            **identifiers,
            "status": "active",
            "metadata": {"exclude_from_llm": key == "private-group"},
        }

    async def event_rows(ids):
        return [
            {
                "event_id": key,
                "source": "chat",
                "timestamp": 50.0,
                "event_type": "USER_MESSAGE",
                "content": f"Evidence for {key}.",
                "metadata": {"exclude_from_llm": key == "private-evidence"},
            }
            for key in ids
        ]

    l1 = SimpleNamespace(fetch_events=event_rows)
    l2 = SimpleNamespace(
        get_episode=group,
        get_experience=group,
        list_episode_events=AsyncMock(side_effect=lambda *, episode_id: [{"event_id": episode_id}]),
        list_experience_members=AsyncMock(
            side_effect=lambda *, experience_id: [
                {"member_type": "event", "member_id": experience_id},
            ]
        ),
        summary_sources_are_active=AsyncMock(return_value=True),
    )
    async with summary_transport() as (pool, bodies):
        store = L3SummaryStore(
            db_path=str(tmp_path / "summary.db"), vector_enabled=False, scenario_llm_pool=pool
        )
        if kind == "episode":
            result = await store.generate_missing_episodic_summaries(
                l1_store=l1,
                l2_store=l2,
                episode_ids=keys,
                max_generations=1,
            )
        else:
            result = await generate_missing_experience_summaries(
                l1_store=l1,
                l2_store=l2,
                l3_store=store,
                experience_ids=keys,
                max_generations=1,
            )
    assert result == {"generated": 1, "attempted": 1, "deferred": 0, "errors": []}
    assert bodies and "Evidence for public." in bodies[0]
    for body in bodies:
        assert "private-group" not in body and "private-evidence" not in body
