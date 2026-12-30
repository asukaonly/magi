"""Passive album policy must also protect private rows without provider labels."""

from dataclasses import replace

import pytest

from _shared.album import CHAT, MONTH, album as album
from _shared.memory_model_transport import summary_transport
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.personal_history import PersonalHistory
from magi.timeline.period_moments import latest_record_preview
from magi.timeline.period_text import moment_title
from memory.test_durable_forgetting import _event


@pytest.mark.parametrize("source", ["chrome_history", "custom_pages"])
async def test_web_search_is_independent_from_passive_reading_and_egress(album, source):
    client, memory = album
    for key, title in (("raw", "Harbor report"), ("restricted", "NSFW · private tab")):
        await memory.l1.store(
            replace(
                _event(key, content=title, timestamp=1_720_000_100),
                source=source,
                user_id=CANONICAL_LOCAL_USER,
                metadata_json={
                    "source_domain": "browser",
                    "activity_snapshot": {
                        "title": title,
                        "privacy_labels": [],
                        "provenance": {"browser": "test"},
                    },
                },
            )
        )
    owner = PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id="local-owner")
    records, _, _ = await owner.page(query="NSFW")
    assert [row["event_id"] for row in records] == ["restricted"]
    assert await latest_record_preview(owner, records[0]) == ""
    assert not (await client.post("album", json=MONTH)).json()["items"]
    async with summary_transport(local=True, replies=['{"picks":["R1"]}']) as (pool, bodies):
        memory.scenario_llm_pool = pool
        offer = (await client.post("album", json=dict(CHAT, intent="prepare"))).json()["offer"]
        assert offer["count"] == 2
        response = await client.post(
            "album", json=dict(CHAT, intent="compare", token=offer["token"])
        )
        assert response.status_code == 200
        assert len(bodies) == 1
        for value in (response.text, bodies[0]):
            assert "Harbor report" not in value and "NSFW" not in value


@pytest.mark.parametrize("label", ["NＳＦＷ post", "private browsing", "密码管理", "%70orn page"])
def test_sensitive_calendar_label_never_falls_back_to_summary(label):
    assert not moment_title(label, "chrome_history", "also private")
