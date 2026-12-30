"""Real timeline route, source evidence, authorization and recall coverage."""

from dataclasses import replace

from _shared.album import MONTH, album as album
from _shared.album_sources import instant, page, song
from _shared.memory_model_transport import summary_transport
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.l2.experiences.organization import OrganizationStore
from magi.memory.personal_history import PersonalHistory
from magi.memory.seal_store import SealStore
from magi.timeline.album import activity

WEB = dict(MONTH, include_web=True)


async def seed(memory):
    for record in [
        song("track1", instant(10), "River"),
        song("track2", instant(10, 11), "Lamp"),
        song("track3", instant(11), "River"),
        song("track4", instant(11, 13), "Missing", blocked=True),
        page("version1", instant(14, 20), "owner/shore/releases/tag/v1.2.3"),
        page("version2", instant(15, 1), "owner/shore/releases/tag/v1.2.4"),
        page("labeled", instant(16), "owner/shore/issues", labeled=True),
    ]:
        await memory.l1.store(record)


async def test_activity_groups_precede_time_sampling_and_need_web_permission(album):
    client, memory = album
    await seed(memory)
    for i in range(8):
        await memory.l1.store(
            page(f"noise{i}", instant(14, 21) + i, "account/private", host="unknown.test")
        )
        await memory.l1.store(
            song(
                f"radio{i}",
                instant(10, 11) + 60 + i,
                "Noise" + str(i),
                artist="Radio",
                origin="userfm",
            )
        )
    view = (await client.post("album", json=MONTH)).json()
    [music] = view["items"]
    assert music["text"] == "Harbor"
    cue = music["cue"]
    assert (cue["count"], cue["distinct"], cue["days"]) == (3, 2, 2)
    assert cue["link"]["first"] == {
        "event_id": "track1",
        "timestamp": instant(10),
        "label": "River",
    }
    assert cue["link"]["last"]["event_id"] == "track3"
    assert "members" not in cue and "revision" not in cue and "Missing" not in str(view)
    response = await client.post("album", json=WEB)
    assert response.status_code == 200
    music2, project = response.json()["items"]
    assert music == music2 and project["text"] == "shore" and project["cue"]["count"] == 2
    assert project["cue"]["link"]["relation"] == "change"
    for value in ("Private page heading", "github.com", "owner/", "labeled", "Noise"):
        assert value not in response.text
    response = await client.post(
        "album",
        json=dict(
            WEB,
            intent="check",
            references=[
                "track1",
                "track2",
                "track3",
                "version1",
                "version2",
                "labeled",
                "track4",
            ],
        ),
    )
    counts = response.json()
    assert counts["preview"] < 5 and counts["excluded"] == 2
    assert counts["selected"] == counts["shortlisted"] == counts["candidates"] == 5
    assert (await client.post("album", json=dict(WEB, include_web=1))).status_code == 422
    assert (
        await client.post("album", json=dict(WEB, import_job_id="x", include_chat=True))
    ).status_code == 422


async def test_non_anchor_member_change_invalidates_approval_and_counters(album):
    client, memory = album
    await seed(memory)
    async with summary_transport(local=True) as (pool, bodies):
        memory.scenario_llm_pool = pool
        offer = (await client.post("album", json=dict(WEB, intent="prepare"))).json()["offer"]
        assert offer["count"] == 2
        store = OrganizationStore(memory.memory_db_path, CANONICAL_LOCAL_USER)
        await store.respond("less", ["track2"], None)
        assert (
            await client.post("album", json=dict(WEB, intent="compare", token=offer["token"]))
        ).status_code == 409
        assert not bodies
        [clip] = (await client.post("album", json=MONTH)).json()["items"]
        assert clip["cue"]["count"] == 2
        history = PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id="local-owner")
        await SealStore(history).seal("track3")
        assert not (await client.post("album", json=MONTH)).json()["items"]


async def test_web_grant_and_partial_coverage_are_independent(album, monkeypatch):
    client, memory = album
    await seed(memory)
    monkeypatch.setattr(activity, "_PAGES_PER_SOURCE", 1)
    for i in range(101):
        await memory.l1.store(
            replace(
                page(f"old{i}", instant(1) + i, "owner/shore/issues"), user_id=CANONICAL_LOCAL_USER
            )
        )
    assert (await client.post("album", json=WEB)).json()["partial"]
    assert not (await client.post("album", json=MONTH)).json()["partial"]
    async with summary_transport() as (pool, bodies):
        memory.scenario_llm_pool = pool
        offer = (await client.post("album", json=dict(WEB, intent="prepare"))).json()["offer"]
        assert (
            await client.post("album", json=dict(MONTH, intent="select", token=offer["token"]))
        ).status_code == 409
        assert not bodies
