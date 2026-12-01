"""Stage and activate an approved registry dependency closure as one transaction."""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from .. import config as app_config
from . import package_files
from .contracts import PluginPackageState
from .dependency_installation import (
    InstallProgressReporter,
    PluginDependencyWorkflowBudget,
)
from .install_types import (
    PluginInstallRollbackError,
    PluginPackageConflictError,
    _PluginInstallActivationPolicy,
    _PluginInstallPlan,
)
from .library_upgrade_plan import RegistryInstallPlan
from .package_identity import (
    compute_installed_package_sha256,
    purge_plugin_bytecode_caches,
    verify_installed_source_sha256,
)
from .package_integrity import package_identity_error
from .package_preconditions import (
    path_identity,
    snapshot_install_state,
)
from .package_publication import (
    build_install_config_updates,
    restore_plugin_config,
)
from .package_staging import _find_directory_manifest, _prepare_user_plugins_root
from .registry_client import PluginRegistrySnapshot

if TYPE_CHECKING:
    from .manager import PluginManager


logger = logging.getLogger(__name__)


def install_coordinated_registry_plan(
    manager: PluginManager,
    review: RegistryInstallPlan,
    *,
    prepared: dict[str, Path],
    snapshot: PluginRegistrySnapshot,
    validate_approval: Callable[[], None],
    check_cancelled: Callable[[], None],
    workflow_budget: PluginDependencyWorkflowBudget,
    progress_reporter: InstallProgressReporter | None = None,
) -> PluginPackageState:
    """Stage the approved closure, then replace and activate it as one unit.

    All backups survive until every connection has reloaded successfully.
    Shutdown callbacks run outside the manager lock; targets and consent
    are revalidated after that gap before any installed files change.
    """
    changes = [item for item in review.changes if item.action != "reuse"]
    plans: dict[str, _PluginInstallPlan] = {}
    staged: dict[str, Path] = {}
    seals: dict[str, str] = {}
    backups: dict[str, Path | None] = {}
    cleanup_backups = False
    try:
        for change in changes:
            check_cancelled()
            plugin_id = change.entry.plugin_id
            workflow_budget.ensure_time_remaining()
            plan = manager._build_install_plan(
                _find_directory_manifest(prepared[plugin_id]),
                _prepare_user_plugins_root(),
                install_origin="registry",
                expected_package_sha256=change.entry.package_sha256,
            )
            plans[plugin_id] = plan
            staged[plugin_id] = package_files.stage_plugin_directory(
                plan.source_dir,
                plan.dest_dir,
                prepare_staging_dir=lambda directory: manager._install_staged_dependencies(
                    directory,
                    progress_reporter=progress_reporter,
                    workflow_budget=workflow_budget,
                ),
            )
            purge_plugin_bytecode_caches(staged[plugin_id])
            verify_installed_source_sha256(staged[plugin_id], change.entry.package_sha256)
            seals[plugin_id] = compute_installed_package_sha256(staged[plugin_id])
            workflow_budget.consume((staged[plugin_id],))

        with manager._lifecycle_write_lock:
            check_cancelled()
            validate_approval()
            saved = {key: snapshot_install_state(manager, key) for key in plans}
            identities = {
                key: (
                    path_identity(plan.dest_dir),
                    path_identity(plan.dest_dir / "plugin.toml"),
                )
                for key, plan in plans.items()
            }
            active = {
                key: owner for key, owner in manager._instance_packages.items() if owner in plans
            }
            setup_ids = set(active).intersection(manager._setup_instances)

        def stop_connections() -> None:
            with manager._lifecycle_write_lock:
                for connection_id, owner in manager._instance_packages.items():
                    if owner in plans:
                        active[connection_id] = owner
                        if connection_id in manager._setup_instances:
                            setup_ids.add(connection_id)
                for key in reversed(plans):
                    manager.unload_plugin(key)
            for key in reversed(plans):
                manager._drain_shutdowns_sync(key)

        @contextmanager
        def quiesced_connections():
            # A lifecycle caller can restart a connection while shutdown
            # callbacks drain. Recheck while acquiring the mutation lock,
            # including during rollback, before touching any package file.
            for _attempt in range(3):
                stop_connections()
                with manager._lifecycle_write_lock:
                    if any(owner in plans for owner in manager._instance_packages.values()):
                        continue
                    yield
                    return
            raise PluginPackageConflictError("Plugin connections kept restarting during upgrade")

        def restore_connections() -> None:
            for connection_id in active:
                # Connection settings, credentials, revision and enablement
                # are owned by the connection store and never rewritten.
                connection = manager.connection_store.get(connection_id)
                if connection is None:
                    continue
                if connection_id in setup_ids and not connection.enabled:
                    manager.setup_connection(connection_id)
                elif connection.enabled:
                    manager.load_connection(connection_id)

        mutated = False
        try:
            with quiesced_connections():
                check_cancelled()
                validate_approval()
                for key, plan in plans.items():
                    if identities[key] != (
                        path_identity(plan.dest_dir),
                        path_identity(plan.dest_dir / "plugin.toml"),
                    ):
                        raise PluginPackageConflictError(
                            f"Install target changed during shutdown: {key}"
                        )
                    if key in manager._instance_packages.values():
                        raise PluginPackageConflictError(f"Plugin restarted during shutdown: {key}")
                    manager._require_no_pending_shutdown(key)
                    # Preserve edits made while package staging or shutdown
                    # ran; only reviewed install identity fields are replaced.
                    saved[key] = snapshot_install_state(manager, key)
                workflow_budget.ensure_time_remaining()
                updates: dict[str, object] = {}
                for change in changes:
                    key = change.entry.plugin_id
                    updates.update(
                        build_install_config_updates(
                            plans[key],
                            snapshot=saved[key],
                            activation_policy=_PluginInstallActivationPolicy.PRESERVE_ENABLED,
                            official=bool(snapshot.official_source and change.entry.official),
                            consented_capabilities=list(change.entry.capabilities),
                            install_origin="registry",
                            registry_source=snapshot.registry_url,
                            registry_repo_url=snapshot.repo_url,
                            installed_package_sha256=seals[key],
                            dependency_package_sha256=change.dependency_package_sha256,
                            reset_existing_config=change.action == "install",
                        )
                    )
                # No consumer is activated against a partially replaced graph.
                mutated = True
                for key, plan in plans.items():
                    backups[key] = package_files.promote_staged_plugin_directory(
                        staged[key],
                        plan.dest_dir,
                    )
                if not app_config.save_config(updates):
                    raise RuntimeError("Failed to persist coordinated plugin installation")
                manager.scan(persist_discovery=False)
                for change in changes:
                    key = change.entry.plugin_id
                    state = manager._require_package(key)
                    if (
                        not package_files.is_managed_plugin_manifest_path(
                            key, state.manifest.manifest_path
                        )
                        or package_identity_error(
                            state.manifest, app_config.get_config().plugins.packages.get(key)
                        )
                        is not None
                    ):
                        raise RuntimeError(f"Coordinated package discovery failed: {key}")
                    manager._capture_plugin_dependencies(
                        state.manifest,
                        registry_source=snapshot.registry_url,
                        registry_repo_url=snapshot.repo_url,
                        dependency_package_sha256=change.dependency_package_sha256,
                    )
                for key in plans:
                    manager.load_plugin(key)
                    check_cancelled()
                for connection_id in setup_ids:
                    connection = manager.connection_store.get(connection_id)
                    if connection is not None and not connection.enabled:
                        manager.setup_connection(connection_id)
                result = manager._require_package(review.target_id)
                check_cancelled()
                manager._request_source_schedule_refresh()
                cleanup_backups = True
        except BaseException as operation_error:
            if not mutated:
                with manager._lifecycle_write_lock:
                    restore_connections()
                raise
            try:
                with quiesced_connections():
                    for key in reversed(backups):
                        destination = plans[key].dest_dir
                        # Remove only the newly published transaction copy.
                        # The old user package is retained in its backup.
                        if destination.exists():
                            destination.replace(staged[key])
                        backup = backups[key]
                        if backup is not None:
                            backup.replace(destination)
                    for key, previous in saved.items():
                        restore_plugin_config(key, previous.config)
                    manager.scan(persist_discovery=False)
                    for key, previous in saved.items():
                        if previous.package_state is not None:
                            state = manager._require_package(key)
                            state.trusted = previous.package_state.trusted
                            state.healthy = previous.package_state.healthy
                            state.last_error = previous.package_state.last_error
                    restore_connections()
                cleanup_backups = True
            except BaseException as rollback_error:
                logger.critical(
                    "Coordinated plugin rollback failed; backups retained", exc_info=True
                )
                raise PluginInstallRollbackError(
                    "Coordinated plugin rollback failed; original package backups were retained"
                ) from rollback_error
            raise operation_error
        return result
    finally:
        for directory in staged.values():
            package_files.discard_plugin_transaction_directory(directory)
        if cleanup_backups:
            for directory in backups.values():
                package_files.discard_plugin_transaction_directory(directory)
