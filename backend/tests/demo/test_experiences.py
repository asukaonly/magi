"""Exercise the shipped edition through real, private L1 and curation stores."""

import pytest

from magi.demo.content import load_edition
from magi.demo.experiences import DemoExperiences
from magi.demo.history import open_history
from magi.memory.application_errors import MemoryApplicationError
from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope, bind_retained_scope
from magi.memory.l2.experiences.curation_reader import ExperienceReader


async def test_experience_memberships_follow_explicit_choices(tmp_path):
    edition = load_edition()
    async with open_history(tmp_path, edition.records) as history:
        albums = DemoExperiences(history, edition.experiences)
        reader = ExperienceReader(history)
        await albums.seed()
        seeded = await albums.list()
        assert seeded == edition.experiences["saved"]
        before = {a["id"]: a for a in seeded}
        assert before["atlas"]["chapters"][-1]["refs"][-1] == "1216-2224"
        assert "tower" not in before
        with pytest.raises(ValueError):
            await albums.accept("1217-2156")

        for choice in ("pin", "pin", "tower", "tower"):
            await albums.accept(choice)
        after = {a["id"]: a for a in await albums.list()}
        assert after["atlas"]["chapters"][:-1] == before["atlas"]["chapters"]
        assert after["atlas"]["chapters"][-1]["refs"] == ["1217-2156", "1218-2237"]
        assert [c["refs"] for c in after["tower"]["chapters"]] == [
            ["1124-1035", "1203-0817", "1210-1814"]
        ]
        assert all(a == after[k] for k, a in before.items() if k != "atlas")

        # Read through an independent reader so edition playback cannot fake persistence.
        saved = await reader.collection(drafts=False, limit=20, cursor=None)
        assert len(saved["items"]) == len(after) == 6
        assert not (await reader.collection(drafts=True, limit=20, cursor=None))["items"]
        for item in saved["items"]:
            details = await reader.detail(item["experience_id"])
            expected = next(a for a in after.values() if a["title"] == item["display_title"])
            assert set(details["source_event_ids"]) == {
                key for chapter in expected["chapters"] for key in chapter["refs"]
            }


async def test_hidden_evidence_cannot_be_read_or_added(tmp_path):
    edition = load_edition()
    async with open_history(tmp_path, edition.records) as history:
        albums = DemoExperiences(history, edition.experiences)
        await albums.seed()
        scope = RetainedSourceScope(
            ("hidden",), lambda e: e["event_id"] not in {"0927-1137", "1218-2237"}
        )
        with bind_retained_scope(scope):
            with pytest.raises(MemoryApplicationError):
                await albums.list()
            with pytest.raises(MemoryApplicationError):
                await albums.accept("pin")
        assert await albums.list() == edition.experiences["saved"]
