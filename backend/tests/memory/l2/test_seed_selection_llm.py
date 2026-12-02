"""Tests for LLM-backed experience seed selection."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from _shared.memory_model_transport import summary_transport


def _seed() -> dict[str, object]:
    return {
        "seed_id": "seed-tokyo",
        "seed_type": "project",
        "status": "candidate",
        "title": "Repeated activity around tokyo",
        "description": "Candidate project seed.",
        "anchor_entity_ids": ["place:tokyo"],
        "anchor_place_ids": [],
        "anchor_topic_keys": ["travel"],
        "time_start": 100.0,
        "time_end": 400.0,
        "confidence": 0.84,
    }


def _evidence_pack() -> dict[str, object]:
    return {
        "seed": _seed(),
        "seed_evidence": [
            {"ref_type": "episode", "ref_id": "ep-ticket", "role": "trigger"},
        ],
        "trigger_episode_ids": ["ep-ticket"],
        "candidate_episodes": [
            {
                "episode_id": "ep-ticket",
                "label": "订新干线车票",
                "summary": "你查询了东京行的新干线票。",
                "time_start": 100.0,
                "time_end": 140.0,
                "primary_entity_ids": ["place:tokyo"],
                "primary_place_ids": [],
                "primary_topic_keys": ["travel"],
            },
            {
                "episode_id": "ep-hotel",
                "label": "筛东京住宿",
                "summary": "你对比了东京住宿位置。",
                "time_start": 200.0,
                "time_end": 280.0,
                "primary_entity_ids": ["place:tokyo"],
                "primary_place_ids": [],
                "primary_topic_keys": ["travel"],
            },
        ],
        "candidate_event_ids": ["evt-1", "evt-2"],
    }


class _FakeBridge:
    def __init__(self, payload: dict[str, object] | Exception) -> None:
        self.payload = payload
        self.calls: list[dict[str, object]] = []

    async def chat_response(self, **kwargs: object) -> SimpleNamespace:
        self.calls.append(dict(kwargs))
        if isinstance(self.payload, Exception):
            raise self.payload
        return SimpleNamespace(content=json.dumps(self.payload, ensure_ascii=False))


@pytest.mark.asyncio
async def test_llm_selector_returns_validated_selection():
    from magi.memory.l2.experiences.seed_selection_llm import (
        ExperienceSeedSelectionLLMService,
    )

    bridge = _FakeBridge({
        "is_experience": True,
        "title": "东京行前规划",
        "one_sentence_review": "你围绕东京行程完成了车票和住宿的关键选择。",
        "included_episode_ids": ["ep-hotel", "ep-hallucinated"],
        "excluded_refs": [{"ref_type": "episode", "ref_id": "ep-ticket", "reason": "准备较早"}],
        "time_start": 999.0,
        "time_end": 1000.0,
        "confidence": 0.9,
        "reason": "LLM selected the concrete travel-planning arc.",
        "primary_entity_ids": ["place:tokyo", "made-up:entity"],
        "primary_place_ids": [],
        "primary_topic_keys": ["travel"],
    })
    service = ExperienceSeedSelectionLLMService(enabled=True, scenario_llm_pool=object())
    service._get_llm_target = lambda: (SimpleNamespace(base_url="http://localhost"), bridge)  # type: ignore[method-assign]

    result = await service.select(dict(_seed()), _evidence_pack())

    assert result["is_experience"] is True
    assert result["title"] == "东京行前规划"
    assert result["included_episode_ids"] == ["ep-hotel"]
    assert result["time_start"] == 200.0
    assert result["time_end"] == 280.0
    assert result["primary_entity_ids"] == ["place:tokyo"]
    assert bridge.calls[0]["json_mode"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["exception", "hallucinated"])
async def test_model_selection_failure_falls_back_to_grounded_evidence(failure):
    from magi.memory.l2.experiences.seed_selection_llm import ExperienceSeedSelectionLLMService

    payload = (
        RuntimeError("llm unavailable")
        if failure == "exception"
        else {
            "is_experience": True,
            "title": "invented title",
            "one_sentence_review": "invented review",
            "included_episode_ids": ["missing-1", "missing-2"],
            "confidence": 0.9,
        }
    )
    bridge = _FakeBridge(payload)
    service = ExperienceSeedSelectionLLMService(enabled=True, scenario_llm_pool=object())
    service._get_llm_target = lambda: (
        SimpleNamespace(base_url="http://localhost"),
        bridge,
    )
    evidence = _evidence_pack()
    evidence["candidate_episodes"].append(
        {
            "episode_id": "ep-unrelated",
            "label": "Unrelated canary",
            "summary": "No matching anchors",
            "time_start": 900.0,
            "time_end": 1000.0,
            "primary_entity_ids": ["project:other"],
            "primary_place_ids": [],
            "primary_topic_keys": ["coding"],
        }
    )
    result = await service.select(dict(_seed()), evidence)
    assert len(bridge.calls) == 1
    assert bridge.calls[0]["json_mode"] is True
    assert result["is_experience"] is True
    assert result["title"] == "Repeated activity around tokyo"
    assert result["included_episode_ids"] == ["ep-ticket", "ep-hotel"]
    assert result["included_event_ids"] == []
    assert result["time_start"] == 100.0
    assert result["time_end"] == 280.0
    assert result["primary_entity_ids"] == ["place:tokyo"]
    assert result["primary_topic_keys"] == ["travel"]
    assert [(ref["ref_type"], ref["ref_id"]) for ref in result["excluded_refs"]] == [
        ("episode", "ep-unrelated")
    ]


@pytest.mark.asyncio
async def test_selector_rejection_is_not_replaced_by_default_selection():
    from magi.memory.l2.experiences.seed_selection import select_experience_from_seed
    from magi.memory.l2.experiences.seed_selection_llm import (
        ExperienceSeedSelectionLLMService,
    )

    service = ExperienceSeedSelectionLLMService(enabled=True, scenario_llm_pool=object())
    service._get_llm_target = lambda: (  # type: ignore[method-assign]
        SimpleNamespace(base_url="http://localhost"),
        _FakeBridge({
            "is_experience": False,
            "title": "东京行前规划",
            "one_sentence_review": "",
            "included_episode_ids": [],
            "confidence": 0.2,
            "reason": "Low-information browsing does not form a real experience.",
        }),
    )

    selection = await select_experience_from_seed(
        seed=dict(_seed()),
        evidence_pack=_evidence_pack(),
        selector=service.select,
    )

    assert selection.is_experience is False
    assert selection.reason == "Low-information browsing does not form a real experience."


@pytest.mark.asyncio
@pytest.mark.parametrize("local", [False, True])
async def test_seed_selector_checks_original_members_at_the_sdk_boundary(local):
    from magi.memory.l2.experiences.seed_selection_llm import build_experience_seed_selector

    seed = {**_seed(), "description": "PRIVATE_SEED_DERIVATION"}
    pack = _evidence_pack()
    episodes = pack["candidate_episodes"]
    ticket_id = "ep-4111111111111111"
    episodes[0]["episode_id"] = ticket_id
    pack["trigger_episode_ids"] = [ticket_id]
    episodes[0]["summary"] = "OLD_DERIVED_SUMMARY_FROM_REMOVED_MEMBER"
    episodes[1]["summary"] = "PRIVATE_HOTEL_SUMMARY"
    episodes.append({**episodes[1], "episode_id": "ep-missing", "summary": "UNKNOWN_ORIGIN"})
    public = {"event_id": "ticket", "content": "Public train reservation evidence"}
    rows = {f"h-{i}": {"event_id": f"h-{i}", "content": "Regular lodging event"} for i in range(501)}
    rows["h-500"] = {"event_id": "h-500", "content": "PRIVATE_HOTEL_ORIGINAL",
                     "metadata_json": {"exclude_from_llm": True}}
    links = {ticket_id: ["ticket"], "ep-hotel": list(rows), "ep-missing": ["gone"]}
    rows["ticket"] = public
    l1 = SimpleNamespace(fetch_events=AsyncMock(side_effect=lambda ids: [rows[i] for i in ids if i in rows]))
    l2 = SimpleNamespace(list_episode_events=AsyncMock(side_effect=lambda *, episode_id, limit: [
        {"event_id": i} for i in (links[episode_id] if limit < 0 else links[episode_id][:limit])
    ]))
    reply = json.dumps({"is_experience": True, "included_episode_ids": [ticket_id if local else "E1", "ep-hotel"],
                        "title": "Train journey", "one_sentence_review": "The tickets were booked."})
    async with summary_transport(local=local, replies=[reply]) as (pool, bodies):
        selector = build_experience_seed_selector(
            scenario_llm_pool=pool, timeout_seconds=10, enabled=True, l1_store=l1, l2_store=l2,
        )
        result = await selector(seed, pack)
    assert len(bodies) == 1
    if local:
        assert "PRIVATE_HOTEL_SUMMARY" in bodies[0]
        assert "PRIVATE_SEED_DERIVATION" in bodies[0]
        assert result["included_episode_ids"] == [ticket_id, "ep-hotel"]
        l1.fetch_events.assert_not_awaited()
    else:
        assert "Public train reservation evidence" in bodies[0]
        for forbidden in ("PRIVATE_", "OLD_DERIVED_", "UNKNOWN_ORIGIN", "ep-hotel", "ep-missing", ticket_id):
            assert forbidden not in bodies[0]
        assert result["included_episode_ids"] == [ticket_id]


@pytest.mark.asyncio
async def test_private_trigger_falls_back_without_a_provider_request_or_model_failure():
    from magi.memory.l2.experiences.seed_selection_llm import ExperienceSeedSelectionLLMService

    diagnostics = {}
    async with summary_transport() as (pool, bodies):
        service = ExperienceSeedSelectionLLMService(
            scenario_llm_pool=pool, diagnostics=diagnostics,
            l2_store=SimpleNamespace(list_episode_events=AsyncMock(return_value=[{"event_id": "private"}])),
            l1_store=SimpleNamespace(fetch_events=AsyncMock(return_value=[
                {"event_id": "private", "content": "Private browsing", "metadata": {"domain": "paypal.com"}},
            ])),
        )
        result = await service.select(_seed(), _evidence_pack())
    assert bodies == []
    assert diagnostics == {"fallbacks": 1}
    assert result["included_episode_ids"] == ["ep-ticket", "ep-hotel"]


@pytest.mark.asyncio
@pytest.mark.parametrize("query, expected_calls", [
    ("Find my rail journey", 1), ("Find my visit to https://paypal.com/login", 0),
])
async def test_manual_organization_checks_the_authored_query_at_the_sdk_boundary(query, expected_calls):
    from magi.memory.l2.experiences.draft_organizer import organize_experience_draft

    episode = _evidence_pack()["candidate_episodes"][0]
    row = {"event_id": "ticket", "content": "Reserved train tickets", "timestamp": 101}
    async with summary_transport(replies=[json.dumps({"is_experience": False})]) as (pool, bodies):
        memory = SimpleNamespace(
            scenario_llm_pool=pool,
            l1=SimpleNamespace(search_events=AsyncMock(return_value=[row]), fetch_events=AsyncMock(return_value=[row])),
            l2=SimpleNamespace(
                list_episodes=AsyncMock(return_value=[episode]),
                find_episode_for_event=AsyncMock(return_value=episode),
                list_episode_events=AsyncMock(return_value=[{"event_id": "ticket"}]),
            ),
        )
        await organize_experience_draft(memory, query_text=query)
    assert len(bodies) == expected_calls
    if expected_calls:
        assert query in bodies[0]
