"""Local embedding ONNX model lifecycle helpers."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any

from ..onnx_runtime import release_onnx_runtime

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _LocalEmbeddingAssets:
    model_dir: Any
    model_path: Any
    tokenizer_path: Any
    meta: Any | None


class LocalEmbeddingLifecycleMixin:
    """Load, unload, and idle-expire a local embedding model."""

    async def _ensure_loaded(self) -> None:
        """Load the ONNX model if not already loaded."""
        if self._session is not None:
            return

        ort, tokenizer_cls = await asyncio.to_thread(_load_optional_embedding_modules)
        assets = await asyncio.to_thread(self._resolve_embedding_assets)
        self._model_config = await asyncio.to_thread(self._read_model_config, assets.model_dir)
        self._apply_model_metadata(assets.model_dir, assets.meta)
        self._model_identity = await asyncio.to_thread(self._compute_model_identity)

        opts = _build_session_options(ort)
        await self._open_embedding_runtime(
            ort=ort,
            tokenizer_cls=tokenizer_cls,
            assets=assets,
            session_options=opts,
        )
        self._last_used = time.monotonic()
        self._schedule_idle_check()
        logger.info(
            "Local embedding model loaded: %s (dim=%s, pooling=%s)",
            self._model_name,
            self._dimension,
            self._pooling,
        )

    def _resolve_embedding_assets(self) -> _LocalEmbeddingAssets:
        model_dir = self._resolve_model_dir()
        if model_dir is None or not model_dir.exists():
            raise FileNotFoundError(
                "Embedding model directory not found. Please download the model first."
            )

        from ..onnx_variants import resolve_variant_path

        meta = self._get_preset_meta()
        variant_override = getattr(self._config, "variant", None)
        model_path = resolve_variant_path(model_dir, meta, override=variant_override)
        if model_path is None:
            raise FileNotFoundError(
                f"No ONNX model found in {model_dir}. "
                f"If you changed the variant override, download it first."
            )

        tokenizer_path = model_dir / "tokenizer.json"
        if not tokenizer_path.exists():
            raise FileNotFoundError(f"tokenizer.json not found in {model_dir}")

        return _LocalEmbeddingAssets(
            model_dir=model_dir,
            model_path=model_path,
            tokenizer_path=tokenizer_path,
            meta=meta,
        )

    @staticmethod
    def _read_model_config(model_dir: Any) -> dict[str, Any]:
        config_path = model_dir / "config.json"
        if config_path.exists():
            return json.loads(config_path.read_text(encoding="utf-8"))
        return {}

    def _apply_model_metadata(self, model_dir: Any, meta: Any | None) -> None:
        if meta:
            self._pooling = meta.pooling
            self._normalize = meta.normalize
            self._dimension = meta.dimension
            self._model_name = meta.id
        else:
            self._pooling = "mean"
            self._normalize = True
            self._dimension = self._model_config.get("hidden_size")
            self._model_name = model_dir.name

    def _compute_model_identity(self) -> str | None:
        from .local_embedding_identity import compute_local_embedding_model_fingerprint

        fingerprint = compute_local_embedding_model_fingerprint(
            self._config,
            runtime_paths=self._runtime_paths,
        )
        return fingerprint.identity_key if fingerprint is not None else None

    async def _open_embedding_runtime(
        self,
        *,
        ort: Any,
        tokenizer_cls: Any,
        assets: _LocalEmbeddingAssets,
        session_options: Any,
    ) -> None:
        logger.info(
            "Loading local embedding model: %s (%s)",
            self._model_name,
            assets.model_path.name,
        )
        session = await asyncio.to_thread(
            ort.InferenceSession,
            str(assets.model_path),
            session_options,
            providers=["CPUExecutionProvider"],
        )
        tokenizer = await asyncio.to_thread(tokenizer_cls.from_file, str(assets.tokenizer_path))
        self._session, self._tokenizer = session, tokenizer

    async def _unload(self) -> None:
        """Unload model and free memory."""
        async with self._lock:
            if self._session is not None:
                model_name = self._model_name
                runtime = [self._session, self._tokenizer]
                self._session = self._tokenizer = None
                await asyncio.to_thread(release_onnx_runtime, runtime)
                logger.info("Local embedding model unloaded: %s", model_name)

    def _schedule_idle_check(self) -> None:
        """Start the idle unload background loop."""
        if self._unload_task is not None and not self._unload_task.done():
            return
        self._unload_task = asyncio.create_task(self._idle_unload_loop())

    async def _idle_unload_loop(self) -> None:
        """Periodically check if the model should be unloaded due to inactivity."""
        check_interval = 60.0
        try:
            while self._session is not None:
                await asyncio.sleep(check_interval)
                idle = time.monotonic() - self._last_used
                if idle >= self._config.idle_timeout_seconds:
                    logger.info(
                        "Local embedding idle for %.0fs (threshold %ds), unloading",
                        idle,
                        self._config.idle_timeout_seconds,
                    )
                    await self._unload()
                    break
        except asyncio.CancelledError:
            pass


def _load_optional_embedding_modules() -> tuple[Any, Any]:
    try:
        import onnxruntime as ort
        from tokenizers import Tokenizer
    except ImportError as exc:
        raise RuntimeError(
            "Local embedding requires optional dependencies: " "pip install onnxruntime tokenizers"
        ) from exc
    return ort, Tokenizer


def _build_session_options(ort: Any) -> Any:
    opts = ort.SessionOptions()
    opts.inter_op_num_threads = 1
    opts.intra_op_num_threads = 4
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    return opts


__all__ = ["LocalEmbeddingLifecycleMixin"]
