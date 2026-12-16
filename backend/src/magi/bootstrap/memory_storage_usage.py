"""Compose storage owners without exposing filenames to the API."""

from collections.abc import Callable
from pathlib import Path

from ..config.memory_models import EmbeddingMode, MemorySettings
from ..config.storage_models import StructuredStorageSettings
from ..memory.embedding.local_embedding_identity import resolve_local_embedding_dimension, resolve_local_embedding_model_dir
from ..memory.local_storage_usage import LocalMemoryStorageUsage
from ..memory.onnx_variants import is_onnx_model_downloaded
from ..memory.storage_usage import MemoryStorageUsage
from ..utils.runtime import RuntimePaths, memory_archive_dir


def _dimension(paths: RuntimePaths, memory: MemorySettings) -> int | None:
    """Read the configured size without starting ONNX or hashing model weights."""
    if memory.embedding.mode != EmbeddingMode.LOCAL or not memory.l1.enabled or not memory.l1.vectors_enabled:
        return None
    settings = memory.embedding.local
    try:
        folder = resolve_local_embedding_model_dir(settings, runtime_paths=paths)
        if folder is None or folder.is_symlink() or not is_onnx_model_downloaded(folder):
            return None
        meta = folder / "config.json"
        if meta.is_symlink() or (meta.exists() and (not meta.is_file() or meta.stat().st_size > 1024 * 1024)):
            return None
        dimension = resolve_local_embedding_dimension(settings, folder)
    except (OSError, ValueError, OverflowError):
        return None
    return dimension if dimension and dimension > 0 else None


def compose_memory_storage_usage(
    paths: RuntimePaths, memory: MemorySettings, structured: StructuredStorageSettings,
    *, current_memory: Callable[[], MemorySettings] | None = None,
) -> MemoryStorageUsage:
    databases = [paths.l1_memory_db_path, paths.memory_db_path]
    if memory.vector_storage.sqlite_path:
        databases.append(Path(memory.vector_storage.sqlite_path).expanduser())
    local = structured.memory_events.connection_id is None and memory.vector_storage.backend == "sqlite_vec"
    return LocalMemoryStorageUsage(
        tuple(databases) if local else None,
        events=paths.l1_memory_db_path if local else None,
        dimension=lambda: _dimension(paths, current_memory() if current_memory else memory),
        archive=memory_archive_dir(paths.memory_dir, memory.archive_path),
        resources=(paths.manual_entry_assets_dir, paths.resources_dir),
        models=(paths.models_cache_dir,),
        backups=(paths.memory_backups_dir,),
    )
