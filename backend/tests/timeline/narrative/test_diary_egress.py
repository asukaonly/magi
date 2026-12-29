"""Inspect complete serialized diary requests without contacting a live provider."""

from __future__ import annotations

from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from _shared.memory_model_transport import summary_transport
from magi.config.memory_models import PrivacyFilterSettings
from magi.config.models import LLMScenario
from magi.memory import model_egress
from magi.memory.manual_entries import ManualEntry, ManualEntryStore
from magi.memory.manual_entries.l1_projector import _build_memory_event
from magi.timeline.narrative.llm_client import DiaryNarrativeLLMClient

from .helpers import DAY, WINDOW, add_episode, add_event, diary

ANSWER = '{"essence_prose":"public diary","slices":[{"episode_id":"e1","slice_narrative":"public slice"}]}'
SCENARIO = LLMScenario.TIMELINE_DIARY_NARRATIVE


@pytest.fixture(autouse=True)
def privacy(monkeypatch):
    settings = PrivacyFilterSettings(blocked_domain_patterns=["private.invalid"], blocked_path_patterns=["*.vault"])
    monkeypatch.setattr(model_egress, "resolve_privacy_filter_settings", lambda: settings)
    return settings


async def note(memory, key, *, excluded):
    stamp = WINDOW.period_start + 120
    entry = ManualEntry(entry_id=key, created_at=stamp, event_at=stamp, body=key, exclude_from_llm=excluded)
    projected = _build_memory_event(entry, predecessor_event_id=None)
    await memory.l1.store(projected)
    await ManualEntryStore(db_path=memory.memory_db_path).create(replace(entry, l1_event_id=projected.event_id))
    return projected.event_id


def configured(memory, pool):
    return diary(memory, DiaryNarrativeLLMClient(scenario_llm_pool=pool))


@pytest.mark.parametrize("local", (False, True), ids=("cloud", "local"))
async def test_diary_checks_full_members_before_compaction_and_json_retry(store, local):
    memory, _ = store
    public = await note(memory, "公开笔记", excluded=False)
    excluded = await note(memory, "用户要求不交给模型", excluded=True)
    await note(memory, "同一时段的无关笔记", excluded=True)
    await add_episode(
        memory, "episode-opaque", public, excluded,
        await add_event(memory, "visible", "ordinary event"),
        await add_event(memory, "nested", "PRIVATE_NESTED", metadata_json={"privacy": {"exclude_from_llm": True}}),
        await add_event(memory, "url", "PRIVATE_URL", metadata_json={"url": "https://private.invalid/path"}),
        await add_event(memory, "long", "PRIVATE_SUFFIX " + "x" * 100 + " 123-45-6789"),
    )
    await memory.l2.update_episode(
        episode_id="episode-opaque", label="PRIVATE_LABEL", user_label="PRIVATE_USER_LABEL",
        primary_topic_keys=["PRIVATE_TOPIC"], primary_entity_ids=["PRIVATE_ENTITY"],
    )
    await add_episode(memory, "separate", await add_event(
        memory, "file", "PRIVATE_PATH", metadata_json={"projection": {"file_path": "/tmp/local.vault"}},
    ))
    async with summary_transport(local=local, replies=["invalid JSON", ANSWER]) as (pool, bodies):
        await configured(memory, pool).generate_for_window(**DAY)
    assert len(bodies) == 2
    for body in bodies:
        assert "ordinary event" in body and "用户原话：公开笔记" in body
        for text in ("用户要求不交给模型", "同一时段的无关笔记", "PRIVATE_LABEL", "PRIVATE_USER_LABEL",
                     "PRIVATE_TOPIC", "PRIVATE_ENTITY", "episode-opaque"):
            assert text not in body
        for text in ("PRIVATE_NESTED", "PRIVATE_URL", "PRIVATE_PATH", "PRIVATE_SUFFIX"):
            assert (text in body) == local
    assert "Output correction" in json.loads(bodies[-1])["messages"][-1]["content"]
    summary = await memory.l3._find_summary_by_insight_key(WINDOW.insight_key)
    expected = {public, "visible"}
    if local:
        expected.update({"nested", "url", "file", "long"})
    assert set(summary["source_event_ids"]) == expected
    assert (await memory.l1.get_active_event(excluded))["content"] == "用户要求不交给模型"


@pytest.mark.parametrize("unknown", [False, True])
async def test_explicit_restrictions_skip_all_requests_even_with_automatic_filtering_off(store, privacy, unknown):
    memory, _ = store
    privacy.enabled = False
    await add_episode(memory, "ep", await add_event(
        memory, "hidden", "PRIVATE_ONLY", metadata_json={"manual_entry": {"exclude_from_llm": True}},
    ))
    async with summary_transport(replies=[ANSWER]) as (pool, bodies):
        if unknown:
            pool.get(SCENARIO)._base_url = None
        result = await configured(memory, pool).generate_for_window(**DAY, force=True)
    assert bodies == []
    assert result.episode_count == result.slices_written == result.essence_prose_chars == 0
    assert await memory.l3._find_summary_by_insight_key(WINDOW.insight_key) is None


async def test_scenario_is_bound_before_reading_sources_and_cannot_switch_to_cloud(store, monkeypatch):
    memory, _ = store
    await add_episode(memory, "ep", await add_event(memory, "secret", "PRIVATE_LOCAL", metadata_json={"local_only": True}))
    async with (
        summary_transport(local=True, replies=[ANSWER]) as (local, local_bodies),
        summary_transport(replies=[ANSWER]) as (cloud, cloud_bodies),
    ):
        selected = local
        calls = []

        def get(scenario):
            calls.append(scenario)
            return selected.get(scenario)

        original = memory.l1.fetch_events

        async def switch(*args, **kwargs):
            nonlocal selected
            rows = await original(*args, **kwargs)
            selected = cloud
            return rows

        monkeypatch.setattr(memory.l1, "fetch_events", switch)
        await configured(memory, SimpleNamespace(get=get)).generate_for_window(**DAY)
        assert calls and set(calls) == {SCENARIO}
        assert not cloud_bodies and not local_bodies
    assert await memory.l3._find_summary_by_insight_key(WINDOW.insight_key) is None


@pytest.mark.parametrize("attempt", [1, 2], ids=["initial", "json-retry"])
@pytest.mark.parametrize("change", ["withdraw", "settings", "endpoint"])
async def test_admission_rechecks_sources_and_recipient_on_every_attempt(store, monkeypatch, privacy, change, attempt):
    from magi.llm.provider_bridge import requests

    memory, _ = store
    await add_episode(memory, "ep", await add_event(memory, "one", "withdrawing this"))
    admissions = 0
    original = requests.require_model_capacity
    async with summary_transport(replies=["invalid JSON", ANSWER]) as (pool, bodies):
        async def admit(context):
            nonlocal admissions
            await original(context)
            admissions += 1
            if admissions != attempt:
                return
            if change == "withdraw":
                await memory.forget_source_event("one")
            elif change == "settings":
                privacy.blocked_path_patterns.append("*.now-private")
            else:
                pool.get(SCENARIO)._base_url = "https://different.invalid"

        monkeypatch.setattr(requests, "require_model_capacity", admit)
        result = await configured(memory, pool).generate_for_window(**DAY)
    assert admissions == attempt
    assert len(bodies) == attempt - 1
    assert result.slices_written == result.essence_prose_chars == 0
    assert await memory.l3._find_summary_by_insight_key(WINDOW.insight_key) is None


async def test_policy_change_during_inference_discards_prose_and_slices(store, monkeypatch, privacy):
    memory, _ = store
    await add_episode(memory, "ep", await add_event(memory, "one", "ordinary text"))
    async with summary_transport(replies=[ANSWER]) as (pool, bodies):
        adapter = pool.get(SCENARIO)
        original = adapter._client.chat.completions.create

        async def change(**kwargs):
            response = await original(**kwargs)
            privacy.enabled = False
            return response

        monkeypatch.setattr(adapter._client.chat.completions, "create", change)
        result = await configured(memory, pool).generate_for_window(**DAY)
    assert len(bodies) == 1
    assert not privacy.enabled
    assert result.slices_written == result.essence_prose_chars == 0
    assert await memory.l3._find_summary_by_insight_key(WINDOW.insight_key) is None
    assert not (await memory.l2.get_episode(episode_id="ep"))["slice_narrative"]


@pytest.mark.parametrize("transition", ["exclude", "delete", "replace"])
async def test_diary_rechecks_manual_owner_when_old_l1_is_still_active(store, monkeypatch, transition):
    from magi.llm.provider_bridge import requests

    memory, _ = store
    key = "pending note"
    event_id = await note(memory, key, excluded=False)
    await add_episode(memory, "ep", event_id)
    entries = ManualEntryStore(db_path=memory.memory_db_path)
    original = requests.require_model_capacity

    async def reserve(context):
        await original(context)
        if transition == "delete":
            assert await entries.request_delete(key, requested_at=WINDOW.period_end)
        elif transition == "replace":
            assert await entries.reserve_l1_projection(key, "next", expected_previous_event_id=event_id)
        else:
            assert await entries.update(key, exclude_from_llm=True)

    monkeypatch.setattr(requests, "require_model_capacity", reserve)
    async with summary_transport(local=True, replies=[ANSWER]) as (pool, bodies):
        await configured(memory, pool).generate_for_window(**DAY)
    assert (await memory.l1.get_active_event(event_id))["content"] == key
    assert not bodies
    assert await memory.l3._find_summary_by_insight_key(WINDOW.insight_key) is None


async def test_rate_limit_retry_cannot_reuse_a_withdrawn_source(store, monkeypatch):
    import httpx

    memory, _ = store
    await add_episode(memory, "ep", await add_event(memory, "one", "withdraw during backoff"))
    async with summary_transport(replies=[ANSWER, ANSWER]) as (pool, bodies):
        send = httpx.MockTransport.handle_async_request

        async def throttle(transport, request):
            response = await send(transport, request)
            if len(bodies) == 1:
                await memory.forget_source_event("one")
                return httpx.Response(429, headers={"x-should-retry": "false"}, json={"error": "busy"})
            return response

        monkeypatch.setattr(httpx.MockTransport, "handle_async_request", throttle)
        monkeypatch.setattr("magi.memory.l2.llm_json_client._RATE_LIMIT_BACKOFF_SECONDS", (0,))
        await configured(memory, pool).generate_for_window(**DAY)
        assert len(bodies) == 1
        assert await memory.l3._find_summary_by_insight_key(WINDOW.insight_key) is None
