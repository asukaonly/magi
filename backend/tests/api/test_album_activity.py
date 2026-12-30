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
        "section": None,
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


async def test_comparison_is_optional_and_prior_omission_expires_preview(album, monkeypatch):
    client, memory = album
    for month in [4, 5, 7]:
        for i in range(7):
            target = month == 7 and i < 3
            await memory.l1.store(
                song(
                    f"song-{month}-{i}",
                    instant(1 + i * 3, month=month),
                    "Cloud" if target else f"Background-{month}-{i}",
                    artist="Harbor" if target else f"Other-{month}-{i}",
                )
            )
    original = activity.collect_observations
    reads = []

    async def track(*args, **kwargs):
        reads.append(args[4:6])
        return await original(*args, **kwargs)

    monkeypatch.setattr(activity, "collect_observations", track)
    [group] = (await client.post("album", json=MONTH)).json()["items"]
    assert group["cue"]["baseline"] is None
    assert reads == [(instant(1, 0), instant(1, 0, month=8))]
    choice = dict(MONTH, compare_history=True)
    response = await client.post("album", json=choice)
    [group] = response.json()["items"]
    assert group["cue"]["baseline"] == "higher" and group["cue"]["count"] == 3
    assert "Background" not in response.text and "song-4" not in response.text
    assert reads[-1] == (instant(1, 0, month=4), instant(1, 0))
    async with summary_transport(local=True) as (pool, bodies):
        memory.scenario_llm_pool = pool
        offer = (await client.post("album", json=dict(choice, intent="prepare"))).json()["offer"]
        store = OrganizationStore(memory.memory_db_path, CANONICAL_LOCAL_USER)
        await store.respond("less", ["song-4-2"], None)
        rejected = await client.post(
            "album", json=dict(choice, intent="compare", token=offer["token"])
        )
        assert rejected.status_code == 409 and not bodies
    [group] = (await client.post("album", json=choice)).json()["items"]
    assert group["cue"]["baseline"] is None
    assert (await client.post("album", json=dict(MONTH, compare_history=1))).status_code == 422
    imported = dict(choice, import_job_id="x", include_chat=True)
    assert (await client.post("album", json=imported)).status_code == 422


async def test_truncated_history_never_contributes_a_comparison(album, monkeypatch):
    client, memory = album
    for day in range(1, 23, 3):
        await memory.l1.store(song(f"current-{day}", instant(day), "Rain"))
    original = activity.collect_observations

    async def short(*args, **kwargs):
        if args[4] < instant(1, 0):
            return [], True
        return await original(*args, **kwargs)

    monkeypatch.setattr(activity, "collect_observations", short)
    result = (await client.post("album", json=dict(MONTH, compare_history=True))).json()
    assert result["partial"] and result["items"][0]["cue"]["baseline"] is None


async def test_ballots_bind_alternative_pairs_and_omit_internal_lineage(album):
    client, memory = album
    await seed(memory)
    await memory.l1.store(song("track5", instant(12), "Pine"))
    # The later span is R1b in the forward ballot, then R2 in reverse.
    replies = ['{"picks":["R1b"]}', '{"picks":["R2"]}']
    async with summary_transport(replies=replies) as (pool, bodies):
        memory.scenario_llm_pool = pool
        offer = (await client.post("album", json=dict(WEB, intent="prepare"))).json()["offer"]
        assert not bodies and offer["rounds"] == 2 and offer["count"] == 2
        cmd = dict(WEB, intent="compare", token=offer["token"])
        response = await client.post("album", json=cmd)
        assert response.status_code == 200, response.text
        [selected] = response.json()["items"]
        assert selected["cue"]["link"]["last"]["event_id"] == "track5"
        assert selected["cue"]["link"]["relation"] == "span"
        assert response.json()["comparison"][0]["cue"]["link"]["relation"] == "return"
        assert (await client.post("album", json=cmd)).status_code == 409
        assert len(bodies) == 2 and bodies[0].index("Harbor") < bodies[0].index("shore")
        assert bodies[1].index("Harbor") > bodies[1].index("shore")
        for body in bodies:
            for fact in ("Pine", "River", "10 10:00", "v1.2.3", "v1.2.4", "releases"):
                assert fact in body
            for forbidden in (
                "Lamp",
                "Missing",
                "track2",
                "track5",
                "version1",
                "owner/",
                "github.com",
                "Private page heading",
                "profile",
                "revision",
                "event_id",
            ):
                assert forbidden not in body


async def test_position_only_votes_cannot_publish_an_accidental_overlap(album):
    client, memory = album
    await seed(memory)
    for i in range(3):
        for d in (1, 2):
            await memory.l1.store(
                song(f"artist{i}-{d}", instant(i + d), "Rain", artist=f"Extra {i}")
            )
    reply = '{"picks":["R1","R2","R3","R4"]}'
    async with summary_transport(replies=[reply, reply]) as (pool, bodies):
        memory.scenario_llm_pool = pool
        offer = (await client.post("album", json=dict(WEB, intent="prepare"))).json()["offer"]
        assert offer["count"] == 5 and offer["rounds"] == 2
        result = (
            await client.post("album", json=dict(WEB, intent="compare", token=offer["token"]))
        ).json()
        assert result["items"] == [] and len(result["comparison"]) == 3
        assert len(bodies) == 2


async def test_withdrawing_a_group_member_during_first_vote_prevents_second_send(
    album, monkeypatch
):
    client, memory = album
    await seed(memory)
    async with summary_transport(replies=['{"picks":["R2"]}', '{"picks":["R1"]}']) as (
        pool,
        bodies,
    ):
        memory.scenario_llm_pool = pool
        offer = (await client.post("album", json=dict(WEB, intent="prepare"))).json()["offer"]
        transport = pool.get("auxiliary")._client._client
        send = transport.send

        async def withdraw(*args, **kwargs):
            reply = await send(*args, **kwargs)
            await OrganizationStore(memory.memory_db_path, CANONICAL_LOCAL_USER).respond(
                "less", ["track2"], None
            )
            return reply

        monkeypatch.setattr(transport, "send", withdraw)
        response = await client.post(
            "album", json=dict(WEB, intent="compare", token=offer["token"])
        )
        assert response.status_code == 409 and len(bodies) == 1
        assert "Harbor" not in response.text and "shore" not in response.text


async def test_invented_pair_in_second_vote_never_leaks_or_falls_back_to_first_vote(album):
    client, memory = album
    await seed(memory)
    replies = ['{"picks":["R1"]}', '{"picks":["R2c"]}', '{"picks":["R2c"]}']
    async with summary_transport(replies=replies) as (pool, bodies):
        memory.scenario_llm_pool = pool
        offer = (await client.post("album", json=dict(WEB, intent="prepare"))).json()["offer"]
        response = await client.post("album", json=dict(WEB, intent="select", token=offer["token"]))
        assert response.status_code >= 400 and len(bodies) == 3
        assert "R2c" not in bodies[2]
        assert "Harbor" not in response.text


async def test_model_can_correct_a_name_once_without_echoing_the_bad_response(album):
    client, memory = album
    await seed(memory)
    replies = ['{"picks":["invented-private-title"]}', '{"picks":["R1"]}', '{"picks":["R2"]}']
    async with summary_transport(local=True, replies=replies) as (pool, bodies):
        memory.scenario_llm_pool = pool
        offer = (await client.post("album", json=dict(WEB, intent="prepare"))).json()["offer"]
        response = await client.post(
            "album", json=dict(WEB, intent="compare", token=offer["token"])
        )
        assert response.status_code == 200, response.text
        assert len(bodies) == 3 and "ONLY allowed values" in bodies[0]
        assert "distinct exact R-prefixed IDs" in bodies[1]
        assert "invented-private-title" not in response.text + "".join(bodies)
        assert [row["text"] for row in response.json()["items"]] == ["Harbor"]


async def test_bad_references_do_not_bypass_revalidation_on_correction(album, monkeypatch):
    client, memory = album
    await seed(memory)
    async with summary_transport(replies=['{"picks":["invalid"]}']) as (pool, bodies):
        memory.scenario_llm_pool = pool
        offer = (await client.post("album", json=dict(WEB, intent="prepare"))).json()["offer"]
        transport = pool.get("auxiliary")._client._client
        send = transport.send

        async def change(*args, **kwargs):
            reply = await send(*args, **kwargs)
            await OrganizationStore(memory.memory_db_path, CANONICAL_LOCAL_USER).respond(
                "less", ["track2"], None
            )
            return reply

        monkeypatch.setattr(transport, "send", change)
        result = await client.post("album", json=dict(WEB, intent="compare", token=offer["token"]))
        assert result.status_code == 409 and len(bodies) == 1
