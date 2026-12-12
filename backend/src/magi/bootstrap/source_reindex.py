"""Offline, consent-scoped maintenance of retained local source search terms."""

from __future__ import annotations

from typing import Any

import aiosqlite
from magi_plugin_sdk.fs import read_managed_bytes

from ..awareness.retained_clues import RetainedClues
from ..config.memory_models import PrivacyFilterSettings
from ..db.storage_bindings import StorageBinding
from ..memory.l1.storage.source_reindex import reindex_source_page
from ..plugins.connections import ConnectionNotFoundError
from ..plugins.storage_runtime import StoragePluginRuntime
from ..utils.runtime import RuntimePaths
from .sqlite_storage_provider import SqliteStorageProvider
from .storage_plugins import build_storage_plugin_runtime, read_mapping, read_storage_settings
from .storage_selection import BINDING_PATHS


def _is_local_owner(paths: RuntimePaths, runtime: StoragePluginRuntime) -> bool:
    payload = read_managed_bytes(paths.data_dir / BINDING_PATHS["memory_events"], max_bytes=16384)
    if not payload:
        return False
    binding = StorageBinding.model_validate_json(payload)
    active = binding.active
    selection = read_storage_settings(paths).memory_events
    if (binding.pending or not active or selection.provider_id != "sqlite" or active.kind != "sqlite"
            or active.plugin_id != "storage-sqlite" or active.identity != SqliteStorageProvider.target_identity):
        return False
    connections = runtime.connections.list("storage-sqlite")
    if selection.connection_id is None and len(connections) != 1:
        return False
    if selection.connection_id is not None and selection.connection_id != active.connection_id:
        return False
    return any(item.enabled and item.connection_id == active.connection_id for item in connections)


def _skip(reason: str) -> dict[str, Any]:
    return {"status": "skipped", "reason": reason, "scanned": 0, "vectors": "unchanged"}


async def run_page(
    paths: RuntimePaths, *, user_id: str, connection_id: str, after_id: int, limit: int, apply: bool,
) -> dict[str, Any]:
    """Revalidate the active owner and current grants on every invocation."""
    journal_path = paths.runtime_dir / "plugin_sources.db"
    config_path = paths.config_dir / "agent.yaml"
    if not config_path.is_file():
        return _skip("missing_configuration")
    if not all(path.is_file() for path in (journal_path, paths.l1_memory_db_path, paths.memory_db_path)):
        return _skip("missing_store")
    runtime = build_storage_plugin_runtime(paths)
    try:
        if not _is_local_owner(paths, runtime):
            return _skip("unverified_local_owner")
        try:
            connection = runtime.connections.get(connection_id)
        except ConnectionNotFoundError:
            return _skip("missing_connection")
        if not connection.enabled:
            return _skip("disabled_connection")
        package = runtime.states.get(connection.plugin_id)
        consent = runtime.packages.get(connection.plugin_id)
        if (not package or not package.trusted or not consent
                or consent.consented_capabilities != package.manifest.capabilities):
            return _skip("unverified_consent")
        allowed = frozenset(
            name for name in package.manifest.projection_sources
            if runtime.connections.collector_binding(connection_id, name) is None
        )
        policy = read_mapping(config_path).get("agent", {}).get("memory", {}).get("privacy_filter", {})
        privacy = PrivacyFilterSettings.model_validate(policy)
        async with aiosqlite.connect(f"{journal_path.as_uri()}?mode=ro", uri=True) as journal:
            verifier = RetainedClues(journal, connection, package.manifest.version, allowed, privacy)
            return await reindex_source_page(
                l1_path=paths.l1_memory_db_path, governance_path=paths.memory_db_path,
                user_id=user_id, connection_id=connection_id, authorize=verifier.authorize,
                after_id=after_id, limit=limit, apply=apply,
            )
    finally:
        await runtime.close()
