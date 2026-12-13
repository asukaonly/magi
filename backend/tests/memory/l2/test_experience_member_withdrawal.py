"""Member exclusions retract only fields that lost their supporting originals."""

from pathlib import Path

import pytest

from magi.memory.application_errors import MemoryApplicationError
from magi.memory.l2.experiences.curation_drafts import DraftStore
from magi.memory.l2.store import L2CognitionStore


@pytest.mark.asyncio
@pytest.mark.parametrize("label_depends_on_b", [True, False])
async def test_remove_and_restore_retracts_dependent_fields_only_in_the_edited_experience(
    tmp_path: Path, label_depends_on_b: bool,
) -> None:
    memory = L2CognitionStore(db_path=str(tmp_path / "memory.db"))
    await memory.initialize()
    times = {"a": 1.0, "b": 2.0}
    owner = DraftStore(memory.db_path, "owner")
    other = DraftStore(memory.db_path, "other")

    async def create(store: DraftStore, request: str) -> str:
        draft = await store.create_draft(request, {}, times)
        revision = (await store.read_draft(draft))["revision"]
        key = await store.confirm(draft, revision, f"confirm-{request}", times)
        async with store.transaction() as db:
            await db.execute(
                """UPDATE experiences SET user_label='Rewritten title',user_note='My note',
                   user_cover_asset_ref='manual-entry-asset://cover-b',magi_interpretation='Old review'
                   WHERE experience_id=?""",
                (key,),
            )
            dependencies = [
                (key, "user_label", "a"),
                (key, "user_cover_asset_ref", "b"),
                (key, "review", "a"),
            ]
            if label_depends_on_b:
                dependencies.append((key, "user_label", "b"))
            await db.executemany(
                "INSERT INTO experience_dependencies VALUES (?,?,?)",
                dependencies,
            )
        return key

    key = await create(owner, "first")
    sibling = await create(owner, "second")
    separate = await create(other, "first")
    sibling_before = await owner.read(sibling)
    other_before = await other.read(separate)

    async def change(action: str) -> None:
        current = await owner.read(key)
        await owner.apply(
            key=key,
            request_id=f"{action}-{current['structure_revision']}",
            command={
                "action": action,
                "event_ids": ["b"],
                "expected_structure_revision": current["structure_revision"],
                "expected_decision_revision": current["decision_revision"],
            },
            times=times,
        )

    await change("remove")
    kept = await owner.read(key)
    assert kept["source_event_ids"] == ["a"] and kept["excluded_event_ids"] == ["b"]
    assert kept["user_note"] == "My note"
    assert kept["user_label"] == (None if label_depends_on_b else "Rewritten title")
    assert kept["user_cover_asset_ref"] is kept["magi_interpretation"] is None
    assert await owner.read(sibling) == sibling_before
    assert await other.read(separate) == other_before
    async with owner.transaction() as db:
        remaining = await db.execute_fetchall(
            "SELECT field,event_id FROM experience_dependencies WHERE experience_id=?", (key,)
        )
        assert [tuple(row) for row in remaining] == ([] if label_depends_on_b else [("user_label", "a")])
        assert await db.execute_fetchall(
            "SELECT 1 FROM experience_cover_reclaims WHERE asset_ref='manual-entry-asset://cover-b'"
        )
    await change("restore")
    restored = await owner.read(key)
    assert restored["source_event_ids"] == ["a", "b"] and not restored["excluded_event_ids"]
    assert restored["user_note"] == "My note"
    assert restored["user_label"] == kept["user_label"]
    assert restored["user_cover_asset_ref"] is None

    await change("remove")
    await memory.forget_source_events(["b"], reason="withdraw")
    after_forget = await owner.read(key)
    assert after_forget["user_note"] == "My note" and not after_forget["excluded_event_ids"]
    assert (await other.read(separate))["user_cover_asset_ref"] is None
    await memory.forget_source_events(["a"], reason="withdraw")
    with pytest.raises(MemoryApplicationError, match="unavailable"):
        await owner.read(key)
