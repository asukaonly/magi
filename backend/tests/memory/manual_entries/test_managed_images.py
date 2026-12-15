from pathlib import Path
import sqlite3

import pytest

from _shared.memory_schema import apply_memory_shared_schema
from magi.memory.assets.sqlite_references import SqliteAssetReferenceRepository
from magi.memory.l2.store import L2CognitionStore
from magi.memory.manual_entries.asset_store import ManualEntryAssetStore
from magi.memory.manual_entries.models import ManualEntry
from magi.memory.manual_entries.store import ManualEntryStore
from magi.memory.personal_history import PersonalHistory
from magi.memory.shared_clear import clear_shared_structured_memory
from magi.timeline.persistence.sqlite_cover import SqliteTimelineCoverRepository


@pytest.mark.asyncio
async def test_staged_and_persisted_owners_prevent_premature_release(tmp_path: Path):
    path = str(tmp_path / "images.db")
    await apply_memory_shared_schema(path)
    assets = ManualEntryAssetStore(media_root=tmp_path)
    owners = SqliteAssetReferenceRepository(path, assets=assets)
    entries = ManualEntryStore(db_path=path)
    covers = SqliteTimelineCoverRepository(db_path=path)
    first = await owners.stage_upload(b"image", content_type="image/png", client_id="first")
    second = await owners.stage_upload(b"image", content_type="image/png", client_id="second")
    assert first == second
    history = PersonalHistory(None, user_id="owner", client_id="first")
    async with owners.claim_attachments([first], history=history) as missing:
        assert not missing
        for key in ("a", "b"):
            await entries.create(ManualEntry(entry_id=key, body=key, created_at=1, event_at=1, attachments=[first]))
    await entries.update("a", attachments=[])
    await owners.reclaim_displaced_images()
    assert assets.has_asset(first)
    window = {"scale": "day", "period_start": 0, "period_end": 1}
    await covers.set_preference(**window, mode="asset", asset_ref=first, source="custom_upload")
    await entries.request_delete("b", requested_at=2)
    await entries.finalize_delete("b", deleted_at=3)
    await owners.reclaim_displaced_images()
    assert assets.has_asset(first)
    await covers.clear_preference(**window)
    await owners.reclaim_displaced_images()
    assert assets.has_asset(first)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE pending_image_uploads SET expires_at=0 WHERE client_id='second'")
    await owners.reclaim_displaced_images()
    assert not assets.has_asset(first)


@pytest.mark.asyncio
async def test_expiry_during_claim_waits_for_last_writer_and_release_is_retryable(tmp_path: Path, monkeypatch):
    path = str(tmp_path / "images.db")
    await apply_memory_shared_schema(path)
    assets = ManualEntryAssetStore(media_root=tmp_path)
    owners = SqliteAssetReferenceRepository(path, assets=assets)
    history = PersonalHistory(None, user_id="owner", client_id="device")
    ref = await owners.stage_upload(b"image", content_type="image/png", client_id=history.client_id)
    with pytest.raises(RuntimeError, match="edit failed"):
        async with owners.claim_attachments([ref], history=history) as missing:
            assert not missing
            async with owners.claim_attachments([ref], history=history) as missing:
                assert not missing
                with sqlite3.connect(path) as db:
                    db.execute("UPDATE pending_image_uploads SET expires_at=0")
                await owners.reclaim_displaced_images()
            await owners.reclaim_displaced_images()
            assert assets.has_asset(ref)
            raise RuntimeError("edit failed")

    second = assets.store_bytes(b"other", content_type="image/png")
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO experience_cover_reclaims(asset_ref) VALUES (?)", (second,))
    original = assets.release

    async def fail_release(target):
        if target == ref:
            raise OSError("busy")
        return await original(target)

    with monkeypatch.context() as patch:
        patch.setattr(assets, "release", fail_release)
        await owners.reclaim_displaced_images()
    assert assets.has_asset(ref)
    assert not assets.has_asset(second)
    await SqliteAssetReferenceRepository(path, assets=assets).reclaim_displaced_images()
    assert not assets.has_asset(ref)


@pytest.mark.asyncio
async def test_full_clear_removes_upload_claims_and_triggered_releases(tmp_path: Path):
    path = str(tmp_path / "images.db")
    await apply_memory_shared_schema(path)
    owners = SqliteAssetReferenceRepository(path, assets=ManualEntryAssetStore(media_root=tmp_path))
    ref = await owners.stage_upload(b"image", content_type="image/png", client_id="first")
    await ManualEntryStore(db_path=path).create(
        ManualEntry(entry_id="entry", body="text", created_at=1, event_at=1, attachments=[ref]),
    )
    # The queue spans several domains. An L2-only clear must preserve it.
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO experience_cover_reclaims(asset_ref) VALUES (?)", (ref,))
    await L2CognitionStore(db_path=path).clear()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT asset_ref FROM experience_cover_reclaims").fetchall() == [(ref,)]
    await clear_shared_structured_memory(path)
    with sqlite3.connect(path) as db:
        assert not db.execute("SELECT * FROM pending_image_uploads").fetchall()
        assert not db.execute("SELECT * FROM experience_cover_reclaims").fetchall()
