"""Tests for the local embedding router's variant-aware download."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from magi.api.routers import local_embedding as router_mod
from magi.config.local_embedding_registry import (
    LocalEmbeddingModelMeta,
    LocalEmbeddingVariantMeta,
)


def _meta_with_variants() -> LocalEmbeddingModelMeta:
    return LocalEmbeddingModelMeta(
        id="qwen3-test",
        label="Qwen3 Test",
        repo="org/repo",
        onnx_repo="onnx-community/repo",
        dimension=1024,
        max_tokens=8192,
        variants={
            "fp32":      LocalEmbeddingVariantMeta(file="onnx/model.onnx",            size_mb=2400),
            "fp16":      LocalEmbeddingVariantMeta(file="onnx/model_fp16.onnx",       size_mb=1200),
            "quantized": LocalEmbeddingVariantMeta(file="onnx/model_quantized.onnx",  size_mb=585),
        },
        default_variant={"darwin_arm64": "fp16", "_fallback": "quantized"},
    )


@pytest.mark.asyncio
async def test_download_only_fetches_chosen_variant_files(tmp_path: Path) -> None:
    """Resolves to fp16 on darwin_arm64; allow_patterns must include only fp16 + sidecar + tokenizer files."""
    meta = _meta_with_variants()
    captured_patterns: list[str] = []

    async def fake_hub_download(repo_id, allow_patterns, local_dir, tracker, proxy_url):
        captured_patterns.extend(allow_patterns)
        target = Path(local_dir) / "onnx"
        target.mkdir(parents=True, exist_ok=True)
        (target / "model_fp16.onnx").touch()
        (Path(local_dir) / "tokenizer.json").touch()
        return str(local_dir)

    with patch.object(router_mod, "download_hub_model", fake_hub_download), \
         patch.object(router_mod, "_download_progress", {}, create=True), \
         patch.object(router_mod, "_download_tasks", {}, create=True), \
         patch.object(router_mod, "detect_platform_key", return_value="darwin_arm64"), \
         patch("magi.memory.onnx_variants.detect_platform_key", return_value="darwin_arm64"):
        await router_mod._download_model_task(meta, tmp_path, variant_override=None)

    # Critical: only fp16 file in patterns, plus its sidecar
    assert "onnx/model_fp16.onnx" in captured_patterns
    assert "onnx/model_fp16.onnx_data" in captured_patterns
    # The `.onnx.data` (dot) form is not a real upstream convention; we only
    # ship `.onnx_data` (underscore).
    assert "onnx/model_fp16.onnx.data" not in captured_patterns
    # Other variants MUST NOT be downloaded
    assert "onnx/model.onnx" not in captured_patterns
    assert "onnx/model_quantized.onnx" not in captured_patterns
    # Sidecars (tokenizer/config) still present
    assert "tokenizer.json" in captured_patterns
    assert "config.json" in captured_patterns
    # Legacy broad patterns must NOT be present
    assert "*.onnx" not in captured_patterns
    assert "onnx/*.onnx" not in captured_patterns


@pytest.mark.asyncio
async def test_download_respects_variant_override(tmp_path: Path) -> None:
    """variant_override='fp32' on darwin_arm64 overrides the default and downloads fp32."""
    meta = _meta_with_variants()
    captured_patterns: list[str] = []

    async def fake_hub_download(repo_id, allow_patterns, local_dir, tracker, proxy_url):
        captured_patterns.extend(allow_patterns)
        target = Path(local_dir) / "onnx"
        target.mkdir(parents=True, exist_ok=True)
        (target / "model.onnx").touch()
        (target / "model.onnx_data").touch()
        (Path(local_dir) / "tokenizer.json").touch()
        return str(local_dir)

    with patch.object(router_mod, "download_hub_model", fake_hub_download), \
         patch.object(router_mod, "_download_progress", {}, create=True), \
         patch.object(router_mod, "_download_tasks", {}, create=True), \
         patch.object(router_mod, "detect_platform_key", return_value="darwin_arm64"), \
         patch("magi.memory.onnx_variants.detect_platform_key", return_value="darwin_arm64"):
        await router_mod._download_model_task(meta, tmp_path, variant_override="fp32")

    assert "onnx/model.onnx" in captured_patterns
    assert "onnx/model.onnx_data" in captured_patterns  # sidecar always probed
    # fp16/quantized must NOT appear
    assert "onnx/model_fp16.onnx" not in captured_patterns
    assert "onnx/model_quantized.onnx" not in captured_patterns


@pytest.mark.asyncio
async def test_download_falls_back_to_legacy_patterns_when_no_variants(tmp_path: Path) -> None:
    """Meta without a variants block (legacy YAML) keeps the old broad allow_patterns."""
    meta = LocalEmbeddingModelMeta(
        id="legacy",
        label="Legacy",
        repo="o/l",
        onnx_repo="o/l",
        dimension=384,
        max_tokens=512,
    )
    captured_patterns: list[str] = []

    async def fake_hub_download(repo_id, allow_patterns, local_dir, tracker, proxy_url):
        captured_patterns.extend(allow_patterns)
        (Path(local_dir) / "model.onnx").touch()
        (Path(local_dir) / "tokenizer.json").touch()
        return str(local_dir)

    with patch.object(router_mod, "download_hub_model", fake_hub_download), \
         patch.object(router_mod, "_download_progress", {}, create=True), \
         patch.object(router_mod, "_download_tasks", {}, create=True):
        await router_mod._download_model_task(meta, tmp_path, variant_override=None)

    assert "*.onnx" in captured_patterns
    assert "onnx/*.onnx" in captured_patterns


@pytest.mark.asyncio
@pytest.mark.parametrize("variant", [None, "quantized"])
async def test_download_http_forwards_optional_variant_to_scheduled_task(
    tmp_path, monkeypatch, variant
):
    import asyncio
    from unittest.mock import AsyncMock
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
    from magi.config.local_embedding_registry import LocalEmbeddingModelRegistry

    meta = _meta_with_variants()
    registry = LocalEmbeddingModelRegistry(models=[meta])
    model_dir = tmp_path / "model_dir"
    paths = MagicMock()
    paths.managed_embedding_model_dir.return_value = str(model_dir)
    download = AsyncMock()
    tasks = {}
    monkeypatch.setattr(router_mod, "get_local_embedding_registry", lambda: registry)
    monkeypatch.setattr(router_mod, "RuntimePaths", lambda: paths)
    monkeypatch.setattr(router_mod, "_download_progress", {})
    monkeypatch.setattr(router_mod, "_download_tasks", tasks)
    monkeypatch.setattr(router_mod, "_download_model_task", download)
    app = FastAPI()
    app.include_router(
        _build_public_router(
            router_mod.local_embedding_router, _PUBLIC_ROUTE_METHODS["local_embedding"]
        ),
        prefix="/api/local-embedding",
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            f"/api/local-embedding/models/{meta.id}/download",
            params={} if variant is None else {"variant": variant},
        )
        assert response.status_code == 200
        assert response.json()["model_id"] == meta.id
        assert response.json()["status"] == "downloading"
        await asyncio.wait_for(tasks[meta.id], timeout=2)
    paths.managed_embedding_model_dir.assert_called_once_with(meta.id)
    download.assert_awaited_once_with(meta, model_dir, variant_override=variant)


@pytest.mark.asyncio
async def test_list_models_includes_variants_with_downloaded_status(tmp_path: Path) -> None:
    """Each model in the list response must include its variants and which are downloaded."""
    from magi.config.local_embedding_registry import LocalEmbeddingModelRegistry

    meta = _meta_with_variants()
    registry = LocalEmbeddingModelRegistry(models=[meta])

    paths = MagicMock()
    model_dir = tmp_path / meta.id
    (model_dir / "onnx").mkdir(parents=True)
    (model_dir / "onnx" / "model_fp16.onnx").touch()  # only fp16 downloaded
    (model_dir / "tokenizer.json").touch()
    paths.managed_embedding_model_dir = MagicMock(return_value=str(model_dir))

    with patch.object(router_mod, "get_local_embedding_registry", return_value=registry), \
         patch.object(router_mod, "RuntimePaths", return_value=paths), \
         patch.object(router_mod, "detect_platform_key", return_value="darwin_arm64"), \
         patch("magi.memory.onnx_variants.detect_platform_key", return_value="darwin_arm64"):
        result = await router_mod.list_models()

    assert len(result) == 1
    info = result[0]
    variant_names = {v.name for v in info.variants}
    assert variant_names == {"fp32", "fp16", "quantized"}
    by_name = {v.name: v for v in info.variants}
    assert by_name["fp16"].downloaded is True
    assert by_name["fp32"].downloaded is False
    assert by_name["quantized"].downloaded is False
    assert info.default_variant == "fp16"  # darwin_arm64 default
    assert by_name["fp32"].size_mb == 2400
    assert by_name["fp32"].file == "onnx/model.onnx"


@pytest.mark.asyncio
async def test_list_models_legacy_model_has_empty_variants_list(tmp_path: Path) -> None:
    """A model without a variants block returns an empty variants list and None default_variant."""
    from magi.config.local_embedding_registry import LocalEmbeddingModelMeta, LocalEmbeddingModelRegistry

    bare_meta = LocalEmbeddingModelMeta(
        id="legacy",
        label="Legacy",
        repo="o/l",
        onnx_repo="o/l",
        dimension=384,
        max_tokens=512,
    )
    registry = LocalEmbeddingModelRegistry(models=[bare_meta])

    paths = MagicMock()
    paths.managed_embedding_model_dir = MagicMock(return_value=str(tmp_path / "legacy"))

    with patch.object(router_mod, "get_local_embedding_registry", return_value=registry), \
         patch.object(router_mod, "RuntimePaths", return_value=paths):
        result = await router_mod.list_models()

    assert len(result) == 1
    info = result[0]
    assert info.variants == []
    assert info.default_variant is None


@pytest.mark.asyncio
async def test_download_status_responds_while_discovery_reads_a_slow_config(tmp_path, monkeypatch):
    import asyncio
    import threading
    from types import SimpleNamespace

    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
    from magi.utils.model_download import DownloadTracker

    for name in ("z-custom", "a-custom", "preset"):
        (tmp_path / name).mkdir()
    (tmp_path / "z-custom" / "config.json").write_text("invalid", encoding="utf-8")
    config = tmp_path / "a-custom" / "config.json"
    config.write_text('{"hidden_size": 256}', encoding="utf-8")
    (config.parent / "onnx").mkdir()
    (config.parent / "onnx" / "model.onnx").touch()
    (config.parent / "tokenizer.json").touch()
    (tmp_path / "unrelated-file").touch()

    monkeypatch.setattr(router_mod, "RuntimePaths", lambda: SimpleNamespace(embedding_models_dir=tmp_path))
    monkeypatch.setattr(router_mod, "get_local_embedding_registry", lambda: SimpleNamespace(list_ids=lambda: ["preset"]))
    monkeypatch.setattr(router_mod, "_download_progress", {"preset": DownloadTracker()})
    monkeypatch.setattr(router_mod, "_download_tasks", {})

    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()
    read_text = Path.read_text

    def slow_read_text(path, *args, **kwargs):
        if path == config:
            loop.call_soon_threadsafe(started.set)
            assert release.wait(5), "Discovery blocked the event loop while reading model metadata"
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", slow_read_text)
    app = FastAPI()
    app.include_router(_build_public_router(router_mod.local_embedding_router, _PUBLIC_ROUTE_METHODS["local_embedding"]))
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as api:
        discovery = asyncio.create_task(api.get("/discovered"))
        try:
            await asyncio.wait_for(started.wait(), timeout=3)
            status = await asyncio.wait_for(api.get("/models/preset/status"), timeout=3)
            assert status.status_code == 200
            assert status.json()["status"] == "downloading"
            assert not discovery.done()
        finally:
            release.set()
            response = await discovery

    assert response.status_code == 200
    rows = response.json()
    assert [row["dir_name"] for row in rows] == ["a-custom", "z-custom"]
    assert rows[0] == {
        "dir_name": "a-custom", "path": str(config.parent), "has_onnx": True,
        "has_tokenizer": True, "has_config": True, "dimension": 256,
    }
    assert rows[1]["has_config"] and rows[1]["dimension"] is None


@pytest.mark.asyncio
async def test_auto_enable_requested_while_finishing_download_is_honored(tmp_path, monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock

    from magi.config.local_embedding_registry import LocalEmbeddingModelRegistry

    meta = _meta_with_variants()
    registry = LocalEmbeddingModelRegistry(models=[meta])
    checking = asyncio.Event()
    release = asyncio.Event()
    activations = []

    async def finalize(model_id, *, auto_enable=False):
        activations.append((model_id, auto_enable))
        if not auto_enable:
            checking.set()
            await release.wait()

    monkeypatch.setattr(router_mod, "get_local_embedding_registry", lambda: registry)
    monkeypatch.setattr(router_mod, "download_hub_model", AsyncMock())
    monkeypatch.setattr(router_mod, "get_config", MagicMock())
    monkeypatch.setattr(router_mod, "_finalize_local_embedding_activation", finalize)
    monkeypatch.setattr(router_mod, "_download_auto_enable", set())
    monkeypatch.setattr(router_mod, "_download_tasks", {})
    monkeypatch.setattr(router_mod, "_download_progress", {})
    monkeypatch.setattr(router_mod, "_download_locks", {})
    task = asyncio.create_task(router_mod._download_model_task(meta, tmp_path))
    router_mod._download_tasks[meta.id] = task
    try:
        await asyncio.wait_for(checking.wait(), timeout=3)
        response = await router_mod.download_model(meta.id, auto_enable=True)
        assert response.status == "downloading"
    finally:
        release.set()
        await task
    assert activations == [(meta.id, False), (meta.id, True)]
    assert not router_mod._download_auto_enable
