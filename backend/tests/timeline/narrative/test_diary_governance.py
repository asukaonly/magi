"""Exercise scheduled diaries against the production memory and timeline stores."""

import pytest

from .helpers import DAY, WINDOW, Recorder, add_episode, add_event, diary, viewport


@pytest.mark.asyncio
async def test_forget_only_source_removes_diary_from_viewport_even_after_forced_run(store):
    memory, timeline = store
    await add_episode(memory, "cycling", await add_event(memory, "ride", "北山街骑行"))
    client = Recorder()
    job = diary(memory, client)
    await job.generate_for_window(**DAY)
    assert (await viewport(timeline))["overview"]["essence_prose"] == "北山街骑行"
    assert await memory.forget_source_event("ride")
    for repeat in (False, True):
        if repeat:
            await job.generate_for_window(**DAY, force=True)
        view = await viewport(timeline)
        assert view["summary"]["event_count"] == 0
        assert view["overview"]["day_summary"]["status"] == "unavailable"
        assert "北山街骑行" not in str(view)
    assert len(client.calls) == 1


@pytest.mark.asyncio
async def test_partial_forget_withdraws_whole_diary_and_sibling_slices_then_rebuilds(store):
    memory, timeline = store
    await add_episode(memory, "a", await add_event(memory, "ride", "北山街骑行"))
    await add_episode(memory, "b", await add_event(memory, "walk", "公园散步", offset=200))
    await memory.l2.update_episode(episode_id="b", user_label="周末", user_note="还想再去", user_pinned=True)
    job = diary(memory, Recorder())
    await job.generate_for_window(**DAY)
    row = await memory.l3._find_summary_by_insight_key(WINDOW.insight_key)
    assert "北山街骑行" in (await memory.l2.get_episode(episode_id="b"))["slice_narrative"]
    assert await memory.forget_source_event("ride")
    assert await memory.l3.get_summary_by_id(row["summary_id"]) is None
    sibling = await memory.l2.get_episode(episode_id="b")
    assert sibling["slice_narrative"] == sibling["slice_sensory_detail"] == ""
    assert sibling["user_note"] == "还想再去"
    assert sibling["user_label"] == "周末"
    assert "北山街骑行" not in str(await viewport(timeline))
    await job.generate_for_window(**DAY)
    regenerated = await memory.l3.get_summary_by_id(row["summary_id"])
    assert regenerated["source_event_ids"] == ["walk"]
    assert regenerated["essence_prose"] == "公园散步"


@pytest.mark.asyncio
async def test_identical_text_replacement_changes_fingerprint_and_replaces_links(store):
    memory, _ = store
    await add_episode(memory, "a", await add_event(memory, "first", "same words"))
    await add_event(memory, "second", "same words")
    client = Recorder()
    job = diary(memory, client)
    for identity in ("first", "second"):
        if identity == "second":
            await memory.l2.remove_episode_events(episode_id="a", event_ids=["first"])
            await memory.l2.add_episode_events(episode_id="a", event_ids=["second"])
        await job.generate_for_window(**DAY)
        row = await memory.l3._find_summary_by_insight_key(WINDOW.insight_key)
        assert row["source_event_ids"] == [identity]
        assert row["source_event_count"] == 1
        links = await memory.l3.list_summary_event_links(row["summary_id"])
        assert [link["event_id"] for link in links] == [identity]
        if identity == "first":
            await memory.l3.set_review_state(
                summary_id=row["summary_id"], review_state="confirmed", user_note="authored",
            )
    assert len(client.calls) == 2
    assert await memory.forget_source_event("first")
    current = await memory.l3.get_summary_by_id(row["summary_id"])
    review = current["insight_metadata"]["review_history"][0]
    assert "content" not in review and "source_event_ids" not in review
    assert review["user_note"] == "authored"


@pytest.mark.asyncio
async def test_paired_standout_and_viewport_require_all_diary_sources(store):
    memory, timeline = store
    await add_episode(memory, "a", await add_event(memory, "ride", "private ride", metadata_json={"local_only": True}))
    await add_episode(memory, "b", await add_event(memory, "walk", "public walk"))
    await memory.l2.update_episode(episode_id="b", user_label="My title", user_pinned=True)
    await diary(memory, Recorder()).generate_for_window(**DAY)
    bounds = dict(period_start=WINDOW.period_start, period_end=WINDOW.period_end)
    assert "private ride" in (await timeline.list_standout(**bounds))[0]["title"]
    assert (await timeline.list_standout(**bounds, client_id="paired"))[0]["title"] == "My title"
    view = await timeline.get_viewport(
        scale="day", start=WINDOW.period_start, end=WINDOW.period_end, client_id="paired",
    )
    assert "private ride" not in str(view)
    assert view["overview"]["day_summary"]["status"] == "unavailable"
    assert await memory.forget_source_event("ride")
    await diary(memory, Recorder()).generate_for_window(**DAY)
    assert (await timeline.list_standout(**bounds, client_id="paired"))[0]["title"] == "public walk"


@pytest.mark.asyncio
@pytest.mark.parametrize("withdraw", ["reject", "delete", "barrier", "regenerate"])
async def test_slices_cannot_outlive_their_summary(store, withdraw):
    import aiosqlite

    memory, _ = store
    await add_episode(memory, "ep", await add_event(memory, "one", "linked text"))
    client = Recorder()
    job = diary(memory, client)
    await job.generate_for_window(**DAY)
    row = await memory.l3._find_summary_by_insight_key(WINDOW.insight_key)
    if withdraw == "delete":
        await memory.l3.delete_summary(row["summary_id"])
    elif withdraw == "reject":
        await memory.l3.set_review_state(summary_id=row["summary_id"], review_state="rejected")
        await job.generate_for_window(**DAY, force=True)
    elif withdraw == "barrier":
        async with aiosqlite.connect(memory.memory_db_path) as db:
            await db.execute("INSERT INTO memory_source_event_tombstones VALUES('one','withdraw',1)")
            await db.commit()
    else:
        class NoSlices(Recorder):
            async def generate(self, **kwargs):
                result = await super().generate(**kwargs)
                result.slices.clear()
                return result

        await diary(memory, NoSlices()).generate_for_window(**DAY, force=True)
    ep = await memory.l2.get_episode(episode_id="ep")
    assert ep["slice_narrative"] == ep["slice_sensory_detail"] == ""
