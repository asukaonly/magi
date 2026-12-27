"""Exercise the isolated public router with real storage and scripted decisions."""

import asyncio
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from magi.api.demo import demo_app
from magi.api.routes import register_api_routes
from magi.demo.content import load_edition
from magi.demo.workspace import Unavailable, Workspace


def _visits(root: Path) -> list[Path]:
    return list(root.iterdir())


async def test_separate_public_surfaces_and_rejected_inputs(tmp_path: Path) -> None:
    product = FastAPI()
    register_api_routes(product)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=product), base_url="http://local"
    ) as client:
        assert (await client.get("/api/demo/state")).status_code == 404

    space = Workspace(tmp_path, load_edition())
    transport = httpx.ASGITransport(app=demo_app(space))
    async with httpx.AsyncClient(transport=transport, base_url="http://local/api/demo/") as client:
        assert (await client.get("state")).status_code == 503
        for path in ["/api/config/", "/api/auth/pair", "/api/memory/statistics", "/openapi.json"]:
            assert (await client.get("http://local" + path)).status_code == 404
        async with space.lifetime():
            initial = (await client.get("state")).json()
            assert "editorial" not in initial["edition"]
            assert all("boundary" not in s for s in initial["stories"])
            assert len(initial["days"]) == 90
            assert [d["date"] for d in initial["days"] if not d["count"]] == [
                "2025-10-05",
                "2025-11-01",
                "2025-11-30",
            ]
            revision = initial["revision"]
            for path, body, status in [
                ("ask", {"id": "train", "revision": revision, "message": "private-canary"}, 422),
                ("ask", {"id": "unknown", "revision": revision}, 404),
                ("ask", {"id": "borrow", "revision": revision}, 409),
                ("ask", {"id": "camp-again", "revision": revision}, 409),
                ("decide", {"revision": revision, "id": "camp", "action": "accepted"}, 404),
                ("search", {"source": "private-canary"}, 404),
                ("search", {"limit": 101}, 422),
                ("search", {"start": "2025-12-20"}, 404),
                ("evidence", {"ids": ["1124-1038.a"]}, 422),
                ("evidence", {"ids": ["1124-1035", "unknown"]}, 404),
                ("reset", {"revision": revision, "home": "private-canary"}, 422),
            ]:
                response = await client.post(path, json=body)
                assert response.status_code == status
                assert "private-canary" not in response.text
            assert (await client.get("state")).json() == initial
            photo = (await client.post("evidence", json={"ids": ["1124-1652"]})).json()["records"][
                0
            ]
            assert "place" not in photo and "shot" not in photo
            assert (await client.get("timeline/2025-12-20")).status_code == 404
            assert (await client.get("timeline/2025-11-24?scale=year")).status_code == 422
        assert (await client.get("state")).status_code == 503
    assert not _visits(tmp_path)


async def test_all_dialogues_and_mutually_exclusive_branches(tmp_path: Path) -> None:
    edition = load_edition()
    space = Workspace(tmp_path, edition)
    transport = httpx.ASGITransport(app=demo_app(space))
    async with (
        space.lifetime(),
        httpx.AsyncClient(transport=transport, base_url="http://local/api/demo/") as client,
    ):
        initial = (await client.get("state")).json()
        revision = initial["revision"]
        seen = set()

        async def change(path: str, **body: str) -> dict:
            nonlocal revision
            response = await client.post(path, json={**body, "revision": revision})
            assert response.status_code == 200, (path, body, response.text)
            data = response.json()
            assert isinstance(data, dict)
            assert data["revision"] != revision
            revision = data["revision"]
            if "turn" in data:
                key = data["turn"]["id"]
                expected = edition.dialogues[key]
                assert data["turn"]["origin"] == "scripted"
                assert data["turn"]["parts"] == expected["parts"]
                refs = {ref for part in expected["parts"] for ref in part.get("refs", [])}
                assert {r["id"] for r in data["evidence"]} == refs
                assert not refs.intersection(edition.turns)
                seen.add(key)
            return data

        before = (await client.get("experiences")).json()["saved"]
        first_page = (await client.post("search", json={"limit": 1})).json()
        assert first_page["next_cursor"]
        for key, prompt in edition.dialogues.items():
            if not prompt.get("requires") or prompt["requires"].endswith(".waiting"):
                await change("ask", id=key)
        await change("decide", id="camp", action="dismissed")
        await change("ask", id="reject")
        await change("ask", id="erase")
        await change("decide", id="pin", action="dismissed")
        await change("decide", id="tower", action="dismissed")
        assert (await client.get("experiences")).json()["saved"] == before
        assert (await client.get("experiences")).json()["suggestions"] == []
        memory = (await client.get("memories")).json()
        assert memory["items"] == [m for m in edition.memories if m["id"] != "camp"]
        camp = next(m for m in edition.memories if m["id"] == "camp")
        assert (
            len((await client.post("evidence", json={"ids": camp["refs"]})).json()["records"]) == 8
        )
        for key in ["help", "camp-again", "borrow", "album-after", "gear"]:
            assert (
                await client.post("ask", json={"id": key, "revision": revision})
            ).status_code == 409
        (old_dir,) = _visits(tmp_path)
        old_revision = revision
        restored = await change("reset")
        assert restored == {**initial, "revision": revision}
        assert not old_dir.exists()
        assert (await client.post("reset", json={"revision": old_revision})).status_code == 409
        assert (
            await client.post("search", json={"cursor": first_page["next_cursor"]})
        ).status_code == 409
        assert (await client.get("experiences")).json()["saved"] == before
        assert (await client.get("memories")).json()["items"] == edition.memories

        result = await change("decide", id="camp", action="clarified")
        assert result["turn"]["id"] == "help"
        assert result["turn"]["user"] == "那是帮阿禾查的。"
        follow_up = await change("ask", id="camp-again")
        assert follow_up["turn"]["user"] == edition.dialogues["reject"]["user"]
        assert follow_up["evidence"] == []
        assert "还不知道" in follow_up["turn"]["parts"][0]["text"]
        assert "还没想过" not in follow_up["turn"]["parts"][0]["text"]
        assert (await client.get("memories")).json() == {**memory, "revision": revision}
        assert (
            len((await client.post("evidence", json={"ids": camp["refs"]})).json()["records"]) == 8
        )
        await change("ask", id="borrow")
        await change("decide", id="pin", action="accepted")
        await change("ask", id="album-after")
        await change("decide", id="tower", action="accepted")
        assert seen == edition.dialogues.keys()
        albums = {r["id"]: r for r in (await client.get("experiences")).json()["saved"]}
        assert set(albums["atlas"]["chapters"][-1]["refs"]) == {"1217-2156", "1218-2237"}
        for key, index, start, end in (
            ("seat", 1, "2025-10-26", "2025-10-26"),
            ("atlas", -1, "2025-12-17", "2025-12-18"),
            ("tower", 0, "2025-11-24", "2025-12-10"),
        ):
            chapter = albums[key]["chapters"][index]
            assert (chapter["start"], chapter["end"]) == (start, end)
        assert set(albums["tower"]["chapters"][0]["refs"]) == {
            "1124-1035",
            "1203-0817",
            "1210-1814",
        }
        assert (
            await client.post("ask", json={"id": "reject", "revision": revision})
        ).status_code == 409
    assert not _visits(tmp_path)


async def test_serializes_writers_and_retires_partial_generation(tmp_path: Path) -> None:
    space = Workspace(tmp_path, load_edition())
    async with (
        space.lifetime(),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=demo_app(space)), base_url="http://local/api/demo/"
        ) as client,
    ):
        revision = (await client.get("state")).json()["revision"]
        responses = await asyncio.gather(
            *(
                client.post("decide", json={"id": "pin", "action": action, "revision": revision})
                for action in ("accepted", "dismissed")
            )
        )
        assert sorted(r.status_code for r in responses) == [200, 409]
        state = (await client.get("state")).json()
        assert len(state["decisions"]) == 1
        with pytest.raises(asyncio.CancelledError):
            async with space.access(state["revision"]) as session:
                await session.decide("tower", "accepted")
                raise asyncio.CancelledError
        with pytest.raises(Unavailable):
            async with space.access():
                pytest.fail("A cancelled write left a readable generation")
        assert not _visits(tmp_path)
