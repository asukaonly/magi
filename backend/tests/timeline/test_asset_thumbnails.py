"""Preview limits, metadata handling, and read-time authority."""

import asyncio
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pillow_heif
from PIL import Image

from magi.media import thumbnails
from magi.memory.manual_entries.asset_store import ManualEntryAssetStore
from magi.timeline.assets import TimelineAssets


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "WEBP"])
async def test_preview_corrects_orientation_strips_metadata_and_does_not_upscale(kind):
    image = Image.new("RGB", (100, 50))
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = "private description"
    stream = BytesIO()
    image.save(stream, format=kind, exif=exif)

    result = await thumbnails.thumbnail((stream.getvalue(), f"image/{kind.lower()}"), edge=256)
    assert result and result[1] == "image/jpeg"
    assert b"private description" not in result[0]
    with Image.open(BytesIO(result[0])) as preview:
        assert preview.size == (50, 100)
        assert not preview.getexif()


async def test_heic_is_converted_to_browser_readable_jpeg():
    if not pillow_heif.libheif_info().get("HEIF"):
        pytest.skip("Fixture requires a HEIF encoder")
    stream = BytesIO()
    pillow_heif.from_pillow(Image.new("RGB", (400, 300))).save(stream)
    result = await thumbnails.thumbnail((stream.getvalue(), "image/heic"), edge=256)
    assert result and result[1] == "image/jpeg"
    with Image.open(BytesIO(result[0])) as preview:
        assert preview.size == (256, 192)


async def test_preview_rejects_invalid_or_oversized_images_without_original_fallback(monkeypatch):
    assert await thumbnails.thumbnail((b"invalid", "image/jpeg"), edge=256) is None
    stream = BytesIO()
    Image.new("RGB", (3, 2)).save(stream, format="PNG")
    monkeypatch.setattr(thumbnails, "_MAX_PIXELS", 5)
    assert await thumbnails.thumbnail((stream.getvalue(), "image/png"), edge=256) is None


@pytest.mark.parametrize("ref", [
    "thumbnail://256/", "thumbnail://640/file:///image.jpg", "thumbnail://256/source-object://abc",
    "thumbnail://256/manual-entry-asset://../photo.jpg", "thumbnail://256/thumbnail://640/{ref}",
    "thumbnail://0256/{ref}", "thumbnail://128/{ref}", "thumbnail://-640/{ref}",
])
async def test_only_one_wrapper_around_a_canonical_ref_is_accepted(ref):
    reads = AsyncMock()
    references = SimpleNamespace(is_visible_reference=AsyncMock(return_value=True))
    assets = TimelineAssets(
        uploads=SimpleNamespace(read=reads), references=references, covers=None, sources=None,
    )
    canonical = ManualEntryAssetStore.reference_for(b"image", content_type="image/jpeg")
    assert await assets.read(ref.format(ref=canonical), SimpleNamespace()) is None
    references.is_visible_reference.assert_not_awaited()
    reads.assert_not_awaited()


async def test_preview_rechecks_manual_access_and_bounds_concurrent_original_reads(tmp_path):
    stream = BytesIO()
    Image.new("RGB", (400, 300)).save(stream, format="PNG")
    store = ManualEntryAssetStore(media_root=tmp_path)
    ref = store.store_bytes(stream.getvalue(), content_type="image/png")
    started = asyncio.Event()
    resume = asyncio.Event()
    visible = True
    reads = 0

    async def read(original):
        nonlocal reads
        reads += 1
        if reads == 2:
            started.set()
        await resume.wait()
        return await store.read(original)

    async def granted(original, *, history):
        assert original == ref
        return visible

    assets = TimelineAssets(
        uploads=SimpleNamespace(read=read),
        references=SimpleNamespace(is_visible_reference=granted),
        covers=None, sources=None,
    )
    tasks = [asyncio.create_task(assets.read(f"thumbnail://256/{ref}", SimpleNamespace())) for _ in range(4)]
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        assert reads == 2
        visible = False
    finally:
        resume.set()
    assert await asyncio.gather(*tasks) == [None] * 4
    assert reads == 2
