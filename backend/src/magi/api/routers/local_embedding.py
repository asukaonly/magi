"""API endpoints for local embedding model management."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ... import i18n as core_i18n
from ...config.local_embedding_registry import (
    LocalEmbeddingModelMeta,
    get_local_embedding_registry,
)
from ...memory.onnx_variants import (
    detect_platform_key,
    is_onnx_model_downloaded,
    resolve_variant_name,
    resolve_variant_path,
)
from ...utils.runtime import RuntimePaths
from ...config import get_config, save_config
from ...config.loader import config_write_guard
from ...config.memory_models import EmbeddingMode
from ...memory.embedding.vector_admin import (
    EmbeddingRebuildPausedError,
    get_embedding_rebuild_manager,
)
from ...utils.model_download import (
    DownloadProgress,
    DownloadTracker,
    ModelDownloadStatus,
    existing_download_directories,
    live_download_state,
    remove_directory,
    run_download_mutation,
)
from ...utils.hub_model_download import download_hub_model
from .memory import dependencies as memory_dependencies

logger = logging.getLogger(__name__)
local_embedding_router = APIRouter()

# Track in-progress downloads keyed by model_id
_download_tasks: dict[str, asyncio.Task[None]] = {}
_download_progress: dict[str, DownloadTracker] = {}
_download_errors: dict[str, str] = {}
_download_locks: dict[str, asyncio.Lock] = {}
_download_auto_enable: set[str] = set()


# ── Response models ─────────────────────────────────────────────────────


class LocalEmbeddingVariantInfo(BaseModel):
    """One quantization variant of a local embedding model."""

    name: str
    file: str
    size_mb: int
    downloaded: bool


class LocalEmbeddingModelInfo(BaseModel):
    """Preset model info with download status."""

    id: str
    label: str
    repo: str
    dimension: int
    max_tokens: int
    pooling: str
    normalize: bool
    size_mb: int
    quantized: bool
    languages: list[str]
    recommended: bool
    description: str
    downloaded: bool
    download_in_progress: bool
    download: DownloadProgress | None = None
    variants: list[LocalEmbeddingVariantInfo] = []
    default_variant: Optional[str] = None


class DiscoveredModel(BaseModel):
    """A model discovered in the external model directory."""

    dir_name: str
    path: str
    has_onnx: bool
    has_tokenizer: bool
    has_config: bool
    dimension: Optional[int] = None


class DownloadStatusResponse(ModelDownloadStatus):
    """Shared byte-based model transfer status."""


# ── Endpoints ───────────────────────────────────────────────────────────


@local_embedding_router.get("/models")
async def list_models() -> list[LocalEmbeddingModelInfo]:
    """List all preset local embedding models with download status."""
    models = await asyncio.to_thread(_read_model_catalog)
    for model in models:
        task = _download_tasks.get(model.id)
        progress = _download_progress.get(model.id)
        model.download_in_progress = task is not None and not task.done()
        model.download = progress.snapshot() if progress else None
    return models


def _read_model_catalog() -> list[LocalEmbeddingModelInfo]:
    registry = get_local_embedding_registry()
    paths = RuntimePaths()
    result: list[LocalEmbeddingModelInfo] = []
    for model in registry.models:
        model_dir = Path(paths.managed_embedding_model_dir(model.id))
        downloaded = is_onnx_model_downloaded(model_dir)

        variants_info: list[LocalEmbeddingVariantInfo] = []
        for vname, vmeta in model.variants.items():
            variants_info.append(
                LocalEmbeddingVariantInfo(
                    name=vname,
                    file=vmeta.file,
                    size_mb=vmeta.size_mb,
                    downloaded=resolve_variant_path(model_dir, model, override=vname) is not None,
                )
            )

        default_variant_name = resolve_variant_name(model) if model.variants else None

        result.append(
            LocalEmbeddingModelInfo(
                id=model.id,
                label=model.label,
                repo=model.repo,
                dimension=model.dimension,
                max_tokens=model.max_tokens,
                pooling=model.pooling,
                normalize=model.normalize,
                size_mb=model.size_mb,
                quantized=model.quantized,
                languages=model.languages,
                recommended=model.recommended,
                description=model.description,
                downloaded=downloaded,
                download_in_progress=False,
                variants=variants_info,
                default_variant=default_variant_name,
            )
        )
    return result


@local_embedding_router.post("/models/{model_id}/download")
async def download_model(
    model_id: str,
    variant: Optional[str] = None,
    auto_enable: bool = False,
) -> DownloadStatusResponse:
    """Trigger download of a preset model.

    Optional ``variant`` query parameter selects a specific ONNX quantization
    variant (e.g. ``fp32``, ``fp16``, ``quantized``). When omitted, the
    platform-preferred default from the registry is used. When ``auto_enable``
    is true, a ready model can activate an eligible, still-disabled setup
    and trigger background vector backfill.
    """
    async with _download_locks.setdefault(model_id, asyncio.Lock()):
        meta = await asyncio.to_thread(_registered_model, model_id)

        # Check if already downloading
        existing_task = _download_tasks.get(model_id)
        if existing_task is not None and not existing_task.done():
            if auto_enable:
                _download_auto_enable.add(model_id)
            progress = _download_progress.get(model_id)
            return DownloadStatusResponse(
                model_id=model_id,
                status="downloading",
                download=progress.snapshot() if progress else None,
            )

        model_dir = await asyncio.to_thread(_managed_model_dir, model_id)
        if meta.variants:
            selected = await asyncio.to_thread(resolve_variant_path, model_dir, meta, override=variant)
            already_downloaded = selected is not None
        else:
            already_downloaded = await asyncio.to_thread(is_onnx_model_downloaded, model_dir)
        if already_downloaded:
            if auto_enable:
                await _finalize_local_embedding_activation(model_id, auto_enable=True)
            return DownloadStatusResponse(model_id=model_id, status="completed")

        # Start download task
        if auto_enable:
            _download_auto_enable.add(model_id)
        _download_progress[model_id] = DownloadTracker()
        _download_errors.pop(model_id, None)
        task = asyncio.create_task(_download_model_task(meta, model_dir, variant_override=variant))
        _download_tasks[model_id] = task

        return DownloadStatusResponse(
            model_id=model_id,
            status="downloading",
            download=_download_progress[model_id].snapshot(),
        )


@local_embedding_router.get("/models/{model_id}/status")
async def get_download_status(model_id: str) -> DownloadStatusResponse:
    """Get download progress for a model."""
    if model_id not in _download_progress and model_id not in _download_tasks:
        status = await asyncio.to_thread(_status_on_disk, model_id)
        if model_id not in _download_progress and model_id not in _download_tasks:
            return status

    progress = _download_progress.get(model_id)
    task = _download_tasks.get(model_id)
    snapshot = progress.snapshot() if progress else None
    error = _download_errors.get(model_id)
    state = live_download_state(snapshot, finished=task is not None and task.done(), error=error)
    return DownloadStatusResponse(model_id=model_id, status=state, download=snapshot, error=error)


@local_embedding_router.post("/models/{model_id}/download/cancel")
async def cancel_download(model_id: str) -> DownloadStatusResponse:
    """Stop all writers before acknowledging cancellation; retain partial files."""
    async with _download_locks.setdefault(model_id, asyncio.Lock()):
        return await _cancel_download(model_id)


async def _cancel_download(model_id: str) -> DownloadStatusResponse:
    _download_auto_enable.discard(model_id)
    task = _download_tasks.get(model_id)
    if task and not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if _download_progress[model_id].phase != "completed":
            _download_progress[model_id].phase = "cancelled"
    return await get_download_status(model_id)


@local_embedding_router.delete("/models/{model_id}")
async def delete_model(model_id: str) -> dict[str, str]:
    """Delete a downloaded model."""
    async with _download_locks.setdefault(model_id, asyncio.Lock()):
        await _cancel_download(model_id)
        model_dir = await asyncio.to_thread(_managed_model_dir, model_id)
        targets = await asyncio.to_thread(existing_download_directories, model_dir)
        if targets:
            for target in targets:
                await remove_directory(target)
            _download_progress.pop(model_id, None)
            _download_errors.pop(model_id, None)
            _download_tasks.pop(model_id, None)
            return {"status": "deleted"}

        raise HTTPException(
            status_code=404,
            detail=core_i18n.t(
                "local_models.errors.not_found_on_disk", fallback="Model not found on disk"
            ),
        )


@local_embedding_router.get("/discovered")
async def discover_external_models() -> list[DiscoveredModel]:
    """Scan the embedding models directory for user-provided models."""
    return await asyncio.to_thread(_discover_external_models)


def _discover_external_models() -> list[DiscoveredModel]:
    paths = RuntimePaths()
    embed_dir = paths.embedding_models_dir
    if not embed_dir.exists():
        return []

    registry = get_local_embedding_registry()
    preset_ids = set(registry.list_ids())
    discovered: list[DiscoveredModel] = []

    for entry in sorted(embed_dir.iterdir()):
        if not entry.is_dir():
            continue
        # Skip preset models (they appear in /models)
        normalized_name = entry.name
        if normalized_name in preset_ids:
            continue

        has_onnx = any(entry.glob("*.onnx")) or any(entry.glob("onnx/*.onnx"))
        has_tokenizer = (entry / "tokenizer.json").exists()
        has_config = (entry / "config.json").exists()
        dimension = None
        if has_config:
            try:
                import json

                cfg = json.loads((entry / "config.json").read_text(encoding="utf-8"))
                dimension = cfg.get("hidden_size")
            except Exception:
                pass

        discovered.append(
            DiscoveredModel(
                dir_name=entry.name,
                path=str(entry),
                has_onnx=has_onnx,
                has_tokenizer=has_tokenizer,
                has_config=has_config,
                dimension=dimension,
            )
        )
    return discovered


# ── Internal helpers ────────────────────────────────────────────────────


def _managed_model_dir(model_id: str) -> Path:
    return Path(RuntimePaths().managed_embedding_model_dir(model_id))


def _registered_model(model_id: str) -> LocalEmbeddingModelMeta:
    model = get_local_embedding_registry().get(model_id)
    if model is None:
        raise HTTPException(
            status_code=404,
            detail=core_i18n.t(
                "local_models.errors.unknown_model",
                fallback="Unknown model: {model_id}",
                model_id=model_id,
            ),
        )
    return model


def _status_on_disk(model_id: str) -> DownloadStatusResponse:
    _registered_model(model_id)
    downloaded = is_onnx_model_downloaded(_managed_model_dir(model_id))
    return DownloadStatusResponse(model_id=model_id, status="completed" if downloaded else "not_found")


_DOWNLOAD_SIDECARS = [
    "tokenizer.json",
    "tokenizer_config.json",
    "config.json",
    "special_tokens_map.json",
    "vocab.txt",
    "sentencepiece.bpe.model",
]


def _legacy_allow_patterns() -> list[str]:
    return [
        "*.onnx",
        "onnx/*.onnx",
        "*.onnx_data",
        "onnx/*.onnx_data",
        *_DOWNLOAD_SIDECARS,
    ]


def _variant_allow_patterns(
    meta: LocalEmbeddingModelMeta,
    *,
    model_id: str,
    variant_override: str | None,
) -> list[str] | None:
    if not meta.variants:
        return _legacy_allow_patterns()

    variant_name = resolve_variant_name(meta, override=variant_override)
    if variant_name is None:
        raise ValueError("model_variant_unavailable")

    variant = meta.variants[variant_name]
    logger.info(
        "Resolved variant %r for model %s (platform=%s, override=%r)",
        variant_name,
        model_id,
        detect_platform_key(),
        variant_override,
    )
    return [
        variant.file,
        f"{variant.file}_data",
        *_DOWNLOAD_SIDECARS,
    ]


def _enable_local_if_off(model_id: str) -> bool:
    """Do not replace an explicit model choice made while the download ran."""
    with config_write_guard():
        memory = get_config().agent.memory
        if not memory.l1.enabled or not memory.l1.vectors_enabled:
            return False
        if memory.embedding.mode != EmbeddingMode.OFF:
            return False
        return save_config({
            "agent.memory.embedding.mode": EmbeddingMode.LOCAL.value,
            "agent.memory.embedding.local.model_source": "managed",
            "agent.memory.embedding.local.managed_model_id": model_id,
        })


async def _finalize_local_embedding_activation(
    model_id: str,
    *,
    auto_enable: bool = False,
) -> None:
    """Optionally activate a downloaded managed model and backfill existing vectors."""
    if auto_enable:
        try:
            if not await run_download_mutation(_enable_local_if_off, model_id):
                return
        except Exception as exc:
            logger.warning(
                "Failed to auto-enable local embedding model %s: %s",
                model_id,
                exc,
            )
            return

    try:
        cfg = (await asyncio.to_thread(get_config)).agent.memory.embedding
    except Exception:
        return
    is_active_local = (
        cfg.mode == EmbeddingMode.LOCAL
        and str(cfg.local.managed_model_id or "").strip() == model_id
    )
    if not is_active_local:
        return

    unified_memory = memory_dependencies._resolve_unified_memory()
    if unified_memory is None:
        return
    try:
        await get_embedding_rebuild_manager().start_rebuild(unified_memory=unified_memory)
    except EmbeddingRebuildPausedError:
        logger.debug("Skipped automatic embedding backfill because rebuilds are paused")
    except Exception as exc:
        logger.warning("Automatic embedding backfill failed to start: %s", exc)


async def _download_model_task(
    meta: LocalEmbeddingModelMeta, model_dir: Path, *, variant_override: str | None = None,
) -> None:
    """Resolve the selected variant, then download with shared transfer semantics."""
    tracker = _download_progress.setdefault(meta.id, DownloadTracker())
    try:
        patterns = _variant_allow_patterns(meta, model_id=meta.id, variant_override=variant_override)
        if not patterns:
            raise ValueError("model_variant_unavailable")
        config = await asyncio.to_thread(get_config)
        await download_hub_model(meta.onnx_repo or meta.repo, patterns, model_dir, tracker, config.network.proxy_url())
    except asyncio.CancelledError:
        _download_auto_enable.discard(meta.id)
        tracker.phase = "cancelled"
        raise
    except Exception:
        _download_auto_enable.discard(meta.id)
        tracker.phase = "failed"
        _download_errors[meta.id] = "model_download_failed"
        logger.exception("Model download failed", extra={"model_id": meta.id})
        return

    try:
        if meta.id not in _download_auto_enable:
            await _finalize_local_embedding_activation(meta.id)
        # An explicit activation can arrive while the current setting is being read.
        if meta.id in _download_auto_enable:
            await _finalize_local_embedding_activation(meta.id, auto_enable=True)
    finally:
        _download_auto_enable.discard(meta.id)
