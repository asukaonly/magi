"""Remove managed plugin packages and provisional dependencies."""

from __future__ import annotations

import logging
import shutil
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from .. import config as app_config
from ..config import PluginSettings
from . import package_files
from .contracts import PluginPackageState
from .discovery import load_plugin_manifest
from .package_integrity import package_identity_error
from .package_preconditions import (
    directory_identity,
    path_identity,
)
from .package_publication import (
    restore_plugin_config,
)
from .provisional_dependencies import (
    ProvisionalLibraryReceipt,
)

if TYPE_CHECKING:
    from .manager import PluginManager


logger = logging.getLogger(__name__)


def managed_uninstall_directory(state: PluginPackageState) -> Path:
    """Return a host-owned package directory or reject destructive removal."""

    plugin_id = state.manifest.plugin_id
    if not package_files.is_managed_plugin_manifest_path(
        plugin_id,
        state.manifest.manifest_path,
    ):
        raise ValueError(
            "Only plugins in Magi's managed plugin directory can be uninstalled. "
            "Disable this plugin or remove its scan path instead."
        )
    return package_files.managed_plugin_directory(plugin_id)


def remove_provisional_registry_library(
    manager: PluginManager,
    receipt: ProvisionalLibraryReceipt,
) -> Path | None:
    """Detach one exact, newly published registry library if it is orphaned.

    The manager wraps this method with its lifecycle lock. The returned
    private directory is intentionally deleted by the caller after that
    lock is released.
    """

    requirement = receipt.requirement
    plugin_id = requirement.plugin_id
    state = manager._package_states.get(plugin_id)
    raw_configured = app_config.get_config().plugins.packages.get(plugin_id)
    configured = (
        PluginSettings.model_validate(raw_configured) if raw_configured is not None else None
    )
    if state is None or configured is None:
        return None

    plugin_dir = Path(state.manifest.plugin_dir).expanduser().resolve(strict=False)
    manifest_path = Path(state.manifest.manifest_path).expanduser().resolve(strict=False)
    expected_plugin_dir = Path(receipt.plugin_dir).expanduser().resolve(strict=False)
    expected_manifest_path = Path(receipt.manifest_path).expanduser().resolve(strict=False)
    identity_matches = bool(
        state.manifest.kind == "library"
        and state.manifest.source == "external"
        and state.trusted
        and configured.trusted
        and configured.install_origin == "registry"
        and configured.registry_source == requirement.registry_source
        and configured.registry_repo_url == requirement.registry_repo_url
        and configured.package_sha256 == requirement.package_sha256
        and tuple(sorted(configured.dependency_package_sha256.items()))
        == receipt.dependency_package_sha256
        and package_identity_error(state.manifest, configured) is None
        and plugin_dir == expected_plugin_dir
        and manifest_path == expected_manifest_path
        and package_files.is_managed_plugin_manifest_path(plugin_id, manifest_path)
        and directory_identity(plugin_dir) == receipt.destination_identity
        and path_identity(manifest_path) == receipt.manifest_identity
    )
    if not identity_matches:
        logger.warning(
            "plugin.provisional_dependency_identity_changed plugin_id=%s",
            plugin_id,
        )
        return None
    if manager.iter_consumers(plugin_id) or has_managed_configured_consumer(plugin_id):
        return None

    was_loaded = state.loaded
    manager.unload_plugin(plugin_id)
    backup_dir = (
        plugin_dir.parent.parent
        / f".{plugin_dir.parent.name}-{plugin_id}-provisional-{uuid.uuid4().hex}"
    )
    try:
        plugin_dir.replace(backup_dir)
        if not app_config.delete_plugin_package(plugin_id):
            raise RuntimeError(f"Failed to remove provisional plugin configuration: {plugin_id}")
    except BaseException:
        if backup_dir.exists() and not plugin_dir.exists():
            backup_dir.replace(plugin_dir)
        state.loaded = was_loaded
        restore_plugin_config(plugin_id, configured)
        raise

    manager._package_states.pop(plugin_id, None)
    manager._request_source_schedule_refresh()
    return backup_dir


def has_managed_configured_consumer(library_id: str) -> bool:
    """Conservatively detect consumers not present in this manager instance."""

    package_configs = list(app_config.get_config().plugins.packages.items())
    for consumer_id, raw_configured in package_configs:
        if consumer_id == library_id:
            continue
        raw_dependency_fingerprints = (
            raw_configured.get("dependency_package_sha256", {})
            if isinstance(raw_configured, dict)
            else getattr(raw_configured, "dependency_package_sha256", {})
        )
        claims_dependency = library_id in raw_dependency_fingerprints
        try:
            configured = PluginSettings.model_validate(raw_configured)
        except (TypeError, ValueError):
            if claims_dependency:
                logger.warning(
                    "plugin.provisional_dependency_consumer_config_invalid "
                    "plugin_id=%s consumer_id=%s",
                    library_id,
                    consumer_id,
                )
                return True
            continue

        if not configured.manifest_path:
            if claims_dependency:
                return True
            continue
        manifest_path = Path(configured.manifest_path).expanduser().resolve(strict=False)
        if not package_files.is_managed_plugin_manifest_path(
            consumer_id,
            manifest_path,
        ):
            if claims_dependency:
                return True
            continue
        try:
            manifest = load_plugin_manifest(manifest_path, source="external")
        except (OSError, ValueError):
            if claims_dependency:
                logger.warning(
                    "plugin.provisional_dependency_consumer_manifest_invalid "
                    "plugin_id=%s consumer_id=%s",
                    library_id,
                    consumer_id,
                )
                return True
            continue
        if library_id not in manifest.depends_on:
            if claims_dependency:
                return True
            continue
        if package_identity_error(manifest, configured) is not None:
            return True
        return True
    return False


def uninstall_plugin(manager: PluginManager, plugin_id: str) -> list[str]:
    """Uninstall a user-installed plugin and remove its files.

    Returns the list of additional plugin_ids that were also removed
    as part of dep-closure garbage collection (i.e. library packages
    whose only consumer was the plugin being uninstalled). The list is
    empty for the common case.

    A library package can only be uninstalled directly when no other
    installed plugin still declares it in ``depends_on`` — otherwise
    the call is rejected.
    """
    state = manager._require_package(plugin_id)
    if state.manifest.source == "builtin":
        raise ValueError(f"Cannot uninstall builtin plugin: {plugin_id}")
    plugin_dir = managed_uninstall_directory(state)

    # Refcount guard for direct library removal: the only way a library
    # is allowed to disappear is if no consumer is left. Plugin-driven
    # uninstall handles its own deps via dep-closure GC below.
    if state.manifest.kind == "library":
        consumers = [cid for cid in manager.iter_consumers(plugin_id) if cid != plugin_id]
        if consumers:
            raise ValueError(
                f"Cannot uninstall library {plugin_id}: still required by {', '.join(consumers)}"
            )

    manager.unload_plugin(plugin_id)

    if plugin_dir.exists():
        shutil.rmtree(plugin_dir)

    if not app_config.delete_plugin_package(plugin_id):
        raise RuntimeError(f"Failed to remove plugin configuration: {plugin_id}")
    manager._package_states.pop(plugin_id, None)

    # Dep-closure GC: recursively remove dependency libraries that no
    # installed package still references.
    gc_removed: list[str] = []
    for dep_id in state.manifest.depends_on:
        dep_state = manager._package_states.get(dep_id)
        if dep_state is None or dep_state.manifest.kind != "library":
            continue
        if manager.iter_consumers(dep_id):
            continue
        try:
            nested_removed = manager.uninstall_plugin(dep_id)
            gc_removed.append(dep_id)
            gc_removed.extend(nested_removed)
        except Exception:
            logger.warning(
                "plugin.dep_gc_failed plugin_id=%s dep_id=%s",
                plugin_id,
                dep_id,
                exc_info=True,
            )

    manager._request_source_schedule_refresh()
    return gc_removed
