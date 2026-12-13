"""Exercise raw draft references and their source validation in governance fixtures."""

from __future__ import annotations

import pytest

from _shared.experience_records import ExperienceRecords


@pytest.mark.asyncio
async def test_experience_draft_round_trip_and_update(l2_store_with_schema):
    store = l2_store_with_schema
    for episode_id in ("ep-train", "ep-camera"):
        await store.create_episode(
            episode_id=episode_id,
            status="active",
            time_start=100.0,
            time_end=500.0,
        )
    draft_id = await ExperienceRecords(store).drafts.create_experience_draft(
        draft_id="draft-japan",
        query_text="2026年5月1日到10日 日本旅行",
        title="日本旅行",
        one_sentence_review="从东京到京都和奈良的一段旅行。",
        time_start=100.0,
        time_end=500.0,
        chapters=[
            {
                "chapter_id": "chapter-1",
                "title": "出发前的准备",
                "summary": "整理车票和住宿。",
                "time_start": 100.0,
                "time_end": 200.0,
                "episode_ids": ["ep-train"],
                "event_ids": ["evt-ticket"],
            }
        ],
        possible_evidence=[
            {
                "ref_type": "episode",
                "ref_id": "ep-camera",
                "title": "挑选相机",
                "summary": "可能和旅行有关。",
                "time_start": 210.0,
                "time_end": 240.0,
            }
        ],
    )

    assert draft_id == "draft-japan"
    draft = await ExperienceRecords(store).drafts.get_experience_draft(draft_id=draft_id)
    assert draft is not None
    assert draft["status"] == "editing"
    assert draft["user_cover_asset_ref"] is None
    assert draft["chapters"][0]["episode_ids"] == ["ep-train"]
    assert draft["possible_evidence"][0]["ref_id"] == "ep-camera"

    updated = await ExperienceRecords(store).drafts.update_experience_draft(
        draft_id=draft_id,
        title="第一次日本旅行",
        one_sentence_review="一段从出发准备到返程都完整留下来的旅行。",
        user_cover_asset_ref="manual-entry-asset://draft-cover.jpg",
    )
    assert updated is True
    drafts = await ExperienceRecords(store).drafts.list_experience_drafts(status="editing")
    assert [item["draft_id"] for item in drafts] == [draft_id]
    assert drafts[0]["title"] == "第一次日本旅行"
    assert drafts[0]["user_cover_asset_ref"] == "manual-entry-asset://draft-cover.jpg"


@pytest.mark.asyncio
async def test_experience_draft_rejects_inactive_episode_references(l2_store_with_schema):
    store = l2_store_with_schema
    await store.create_episode(
        episode_id="ep-active",
        status="active",
        time_start=100.0,
        time_end=200.0,
    )
    await store.create_episode(
        episode_id="ep-private",
        status="invalidated",
        time_start=100.0,
        time_end=200.0,
    )

    await ExperienceRecords(store).drafts.create_experience_draft(
        draft_id="draft-active",
        query_text="Active draft",
        title="Active draft",
        one_sentence_review="Active evidence only",
        time_start=100.0,
        time_end=200.0,
        chapters=[{"episode_ids": ["ep-active"], "event_ids": []}],
        possible_evidence=[],
    )

    with pytest.raises(ValueError, match="not active"):
        await ExperienceRecords(store).drafts.update_experience_draft(
            draft_id="draft-active",
            chapters=[{"episode_ids": ["ep-private"], "event_ids": []}],
        )
    draft = await ExperienceRecords(store).drafts.get_experience_draft(draft_id="draft-active")
    assert draft is not None
    assert draft["chapters"][0]["episode_ids"] == ["ep-active"]

    with pytest.raises(ValueError, match="not active"):
        await ExperienceRecords(store).drafts.create_experience_draft(
            draft_id="draft-private",
            query_text="Private draft",
            title="Private draft",
            one_sentence_review="Must not persist",
            time_start=100.0,
            time_end=200.0,
            chapters=[{"episode_ids": ["ep-private"], "event_ids": []}],
            possible_evidence=[],
        )
    assert await ExperienceRecords(store).drafts.get_experience_draft(draft_id="draft-private") is None
