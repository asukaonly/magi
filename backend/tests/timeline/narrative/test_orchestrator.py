"""Exercise diary orchestration with real memory stores and a stubbed model."""

import asyncio

import pytest

from magi.timeline.narrative.output_schema import DiaryNarrativeOutput, DiarySliceNarrative

from .helpers import DAY, WINDOW, Recorder, add_episode, add_event, diary


@pytest.mark.asyncio
async def test_generate_for_window_writes_essence_to_l3_and_narratives_to_l2(store):
    memory, _ = store
    await add_episode(memory, "ep-a", await add_event(memory, "a", "下午读文档"))
    await add_episode(memory, "ep-b", await add_event(memory, "b", "深夜还亮着屏", offset=300))

    class Client(Recorder):
        async def generate(self, **kwargs):
            self.calls.append(kwargs)
            return DiaryNarrativeOutput(
                essence_prose="这是一段周日的样子。",
                narrative_style="diary_2p",
                slices=[
                    DiarySliceNarrative("ep-a", "下午你读了文档。", "光线柔软。"),
                    DiarySliceNarrative("ep-b", "深夜还亮着屏。"),
                    DiarySliceNarrative("missing", "unknown"),
                ],
            )

    client = Client()
    job = diary(memory, client)
    result = await job.generate_for_window(**DAY)
    assert result.episode_count == result.slices_written == 2
    assert result.essence_prose_chars > 0
    ep_a = await memory.l2.get_episode(episode_id="ep-a")
    assert ep_a["slice_narrative"] == "下午你读了文档。"
    assert ep_a["slice_sensory_detail"] == "光线柔软。"
    ep_b = await memory.l2.get_episode(episode_id="ep-b")
    assert ep_b["slice_narrative"] == "深夜还亮着屏。"
    assert ep_b["slice_sensory_detail"] == ""
    found = await memory.l3._find_summary_by_insight_key(WINDOW.insight_key)
    assert found["narrative_style"] == "diary_2p"
    assert found["essence_prose"] == "这是一段周日的样子。"
    assert set(found["source_event_ids"]) == {"a", "b"}
    assert len(client.calls) == 1
    await job.generate_for_window(**DAY)
    assert len(client.calls) == 1
    await add_episode(memory, "ep-c", await add_event(memory, "c", "Later evidence"))
    await job.generate_for_window(**DAY)
    assert len(client.calls) == 2
    await job.generate_for_window(**DAY, force=True)
    assert len(client.calls) == 3


@pytest.mark.asyncio
async def test_generate_for_window_skips_empty_or_unattributed_inputs(store):
    memory, _ = store
    client = Recorder()
    job = diary(memory, client)
    for case in ("none", "missing", "unrelated"):
        if case == "missing":
            await add_episode(memory, "empty", "missing")
            await memory.l2.update_episode(episode_id="empty", label="Not evidence")
        if case == "unrelated":
            await add_event(memory, "other", "same time")
        result = await job.generate_for_window(**DAY, force=True)
        assert result.episode_count == result.essence_prose_chars == 0
    assert client.calls == []
    assert await memory.l3._find_summary_by_insight_key(WINDOW.insight_key) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("slices", [[], [DiarySliceNarrative("ep", "orphan")]])
async def test_empty_or_slices_only_output_does_not_replace_saved_diary(store, slices):
    memory, _ = store
    await add_episode(memory, "ep", await add_event(memory, "a", "existing prose"))
    await diary(memory, Recorder()).generate_for_window(**DAY)
    before = await memory.l3._find_summary_by_insight_key(WINDOW.insight_key)

    class Unavailable(Recorder):
        async def generate(self, **kwargs):
            self.calls.append(kwargs)
            return DiaryNarrativeOutput(slices=slices)

    client = Unavailable()
    result = await diary(memory, client).generate_for_window(**DAY, force=True)
    assert result.essence_prose_chars == result.slices_written == 0
    ep = await memory.l2.get_episode(episode_id="ep")
    assert ep["slice_narrative"] == ep["slice_sensory_detail"] == "existing prose"
    assert await memory.l3._find_summary_by_insight_key(WINDOW.insight_key) == before
    assert len(client.calls) == 1


@pytest.mark.asyncio
async def test_only_selected_episode_members_in_half_open_period_supply_text_and_lineage(store):
    memory, _ = store
    await add_episode(memory, "ep-a",
                      await add_event(memory, "a", "论文导读", offset=0),
                      await add_event(memory, "dup", "论文导读", offset=150),
                      await add_event(memory, "early", "yesterday", offset=-1),
                      await add_event(memory, "late", "tomorrow", offset=WINDOW.period_end - WINDOW.period_start))
    await add_episode(memory, "ep-b", await add_event(memory, "b", "设计文档", offset=350))
    await add_event(memory, "stranger", "unrelated")
    await memory.l2.add_episode_events(
        episode_id="ep-a", event_ids=[await add_event(memory, "excluded", "not a member")],
        membership_role="excluded",
    )
    client = Recorder()
    await diary(memory, client).generate_for_window(**DAY)
    assert client.calls[0]["excerpts_by_episode"] == {"ep-a": ["论文导读"], "ep-b": ["设计文档"]}
    summary = await memory.l3._find_summary_by_insight_key(WINDOW.insight_key)
    assert set(summary["source_event_ids"]) == {"a", "b"}
    assert summary["source_event_count"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["clear", "edit", "forget"])
async def test_model_wait_releases_guard_and_discards_stale_diary(store, change):
    memory, _ = store
    await add_episode(memory, "ep", await add_event(memory, "a", "original"))
    entered, release = asyncio.Event(), asyncio.Event()

    class DelayedClient(Recorder):
        async def generate(self, **kwargs):
            entered.set()
            await release.wait()
            return await super().generate(**kwargs)

    task = asyncio.create_task(diary(memory, DelayedClient()).generate_for_window(**DAY))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        async with asyncio.timeout(5):
            if change == "clear":
                await memory.clear_all_memory()
                # Even an identical re-import cannot restore the previous generation.
                await add_episode(memory, "ep", await add_event(memory, "a", "original"))
            elif change == "forget":
                await memory.forget_source_event("a")
            else:
                await memory.l2.remove_episode_events(episode_id="ep", event_ids=["a"])
                await memory.l2.add_episode_events(
                    episode_id="ep", event_ids=[await add_event(memory, "replacement", "original")],
                )
    finally:
        release.set()
        result = await task
    assert result.essence_prose_chars == result.slices_written == 0
    assert await memory.l3._find_summary_by_insight_key(WINDOW.insight_key) is None
    assert not (await memory.l2.get_episode(episode_id="ep"))["slice_narrative"]
