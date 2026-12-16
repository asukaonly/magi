"""Compose storage owners without exposing filenames to the API."""

from pathlib import Path

from ..config.memory_models import MemorySettings
from ..config.storage_models import StructuredStorageSettings
from ..memory.local_storage_usage import LocalMemoryStorageUsage
from ..memory.storage_usage import MemoryStorageUsage
from ..utils.runtime import RuntimePaths, memory_archive_dir


def compose_memory_storage_usage(
    paths: RuntimePaths, memory: MemorySettings, structured: StructuredStorageSettings,
) -> MemoryStorageUsage:
    databases = [paths.l1_memory_db_path, paths.memory_db_path]
    if memory.vector_storage.sqlite_path:
        databases.append(Path(memory.vector_storage.sqlite_path).expanduser())
    local = structured.memory_events.connection_id is None and memory.vector_storage.backend == "sqlite_vec"
    return LocalMemoryStorageUsage(
        tuple(databases) if local else None,
        archive=memory_archive_dir(paths.memory_dir, memory.archive_path),
        resources=(paths.manual_entry_assets_dir, paths.resources_dir),
        models=(paths.models_cache_dir,),
        backups=(paths.memory_backups_dir,),
    )
