"""Publish a staged plugin package and roll back failed activation."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from .. import config as app_config
from ..config import PluginSettings
from . import package_files
from .contracts import PluginCapability, PluginPackageState
from .dependency_installation import (
    InstallProgressReporter,
    PluginDependencyWorkflowBudget,
)
from .install_types import (
    PluginDependencyValidationError,
    PluginDirectoryInstallOutcome,
    PluginRegistrySourceConflictError,
    _PluginInstallActivationPolicy,
    _PluginInstallPlan,
    _PluginInstallSnapshot,
    _PluginInstallTarget,
)
from .operation_execution import plugin_preparation_slot
from .package_identity import (
    compute_installed_package_sha256,
    purge_plugin_bytecode_caches,
    verify_installed_source_sha256,
)
from .package_integrity import package_identity_error
from .package_preconditions import (
    assert_plugin_install_target_unchanged,
    assert_registry_update_source,
    directory_identity,
    path_identity,
    snapshot_install_state,
)
from .package_staging import _report_install_progress

if TYPE_CHECKING:
    from .manager import PluginManager


def replace_plugin_package(
    manager: PluginManager,
    plan: _PluginInstallPlan,
    *,
    progress_reporter: InstallProgressReporter | None,
    stage_message: str,
    activation_policy: _PluginInstallActivationPolicy,
    official: bool | None = None,
    consented_capabilities: list[PluginCapability] | None,
    install_origin: str,
    registry_source: str | None = None,
    registry_repo_url: str | None = None,
    dependency_package_sha256: dict[str, str] | None = None,
    dependency_workflow_budget: PluginDependencyWorkflowBudget | None = None,
    reject_existing: bool,
    expected_registry_update_source: tuple[str, str] | None = None,
) -> PluginDirectoryInstallOutcome:
    """Prepare a package without the lifecycle lock, then commit it briefly."""

    manager._reject_unmanaged_package_dependencies(
        plan.manifest,
        install_origin=install_origin,
    )
    if reject_existing:
        manager._reject_sideload_overwrite(plan)
    if expected_registry_update_source is not None:
        assert_registry_update_source(
            plan.plugin_id,
            expected_registry_update_source,
        )
    expected_target = manager._capture_plugin_install_target(
        plan,
        validate_dependencies=activation_policy is not _PluginInstallActivationPolicy.DISABLE,
        registry_source=registry_source,
        registry_repo_url=registry_repo_url,
        dependency_package_sha256=dependency_package_sha256 or {},
    )

    def prepare_staging_dir(staged_dir: Path) -> None:
        if dependency_workflow_budget is not None:
            dependency_workflow_budget.ensure_time_remaining()
        _report_install_progress(progress_reporter, "stage", stage_message, 48.0)
        manager._install_staged_dependencies(
            staged_dir,
            progress_reporter=progress_reporter,
            workflow_budget=dependency_workflow_budget,
        )

    with plugin_preparation_slot():
        staged_dir = package_files.stage_plugin_directory(
            plan.source_dir,
            plan.dest_dir,
            prepare_staging_dir=prepare_staging_dir,
        )
    installed_package_sha256: str | None = None
    if plan.package_sha256 is not None:
        purge_plugin_bytecode_caches(staged_dir)
        verify_installed_source_sha256(
            staged_dir,
            plan.package_sha256,
        )
        installed_package_sha256 = compute_installed_package_sha256(staged_dir)
    backup_dir: Path | None = None
    try:
        if dependency_workflow_budget is not None:
            dependency_workflow_budget.ensure_time_remaining()
        outcome, backup_dir = manager._commit_staged_plugin_package(
            plan,
            staged_dir=staged_dir,
            progress_reporter=progress_reporter,
            activation_policy=activation_policy,
            official=official,
            consented_capabilities=consented_capabilities,
            install_origin=install_origin,
            registry_source=registry_source,
            registry_repo_url=registry_repo_url,
            installed_package_sha256=installed_package_sha256,
            dependency_package_sha256=dependency_package_sha256 or {},
            reject_existing=reject_existing,
            expected_registry_update_source=expected_registry_update_source,
            expected_target=expected_target,
        )
        return outcome
    finally:
        package_files.discard_plugin_transaction_directory(staged_dir)
        package_files.discard_plugin_transaction_directory(backup_dir)


def commit_staged_plugin_package(
    manager: PluginManager,
    plan: _PluginInstallPlan,
    *,
    staged_dir: Path,
    progress_reporter: InstallProgressReporter | None,
    activation_policy: _PluginInstallActivationPolicy,
    official: bool | None,
    consented_capabilities: list[PluginCapability] | None,
    install_origin: str,
    registry_source: str | None,
    registry_repo_url: str | None,
    installed_package_sha256: str | None,
    dependency_package_sha256: dict[str, str],
    reject_existing: bool,
    expected_registry_update_source: tuple[str, str] | None,
    expected_target: _PluginInstallTarget,
) -> tuple[PluginDirectoryInstallOutcome, Path | None]:
    """Commit an already-prepared package as one lifecycle mutation.

    ``PluginManager`` wraps this hook with its lifecycle write lock. Keep
    extraction, copying, dependency preparation, and transaction cleanup
    in ``_replace_plugin_package`` so this critical section stays short.
    """

    reusable_library = reuse_matching_registry_library(
        manager,
        plan,
        install_origin=install_origin,
        registry_source=registry_source,
        registry_repo_url=registry_repo_url,
        installed_package_sha256=installed_package_sha256,
        dependency_package_sha256=dependency_package_sha256,
    )
    if reusable_library is not None:
        return (
            build_directory_install_outcome(
                manager,
                reusable_library,
                created_by_this_commit=False,
            ),
            None,
        )

    if reject_existing:
        manager._reject_sideload_overwrite(plan)
    if expected_registry_update_source is not None:
        assert_registry_update_source(
            plan.plugin_id,
            expected_registry_update_source,
        )
    assert_plugin_install_target_unchanged(
        manager,
        plan,
        expected_target,
        validate_dependencies=activation_policy is not _PluginInstallActivationPolicy.DISABLE,
        registry_source=registry_source,
        registry_repo_url=registry_repo_url,
        dependency_package_sha256=dependency_package_sha256,
    )

    snapshot = snapshot_install_state(manager, plan.plugin_id)
    installed_state: PluginPackageState | None = None
    installed_outcome: PluginDirectoryInstallOutcome | None = None
    config_write_attempted = False
    state_restored = False
    created_by_this_commit = bool(
        snapshot.package_state is None
        and snapshot.config is None
        and expected_target.destination_identity is None
        and expected_target.manifest_identity is None
    )
    enabled_after_swap = resolve_enabled_after_swap(
        snapshot,
        activation_policy=activation_policy,
    )
    config_updates = build_install_config_updates(
        plan,
        snapshot=snapshot,
        activation_policy=activation_policy,
        official=official,
        consented_capabilities=consented_capabilities,
        install_origin=install_origin,
        registry_source=registry_source,
        registry_repo_url=registry_repo_url,
        installed_package_sha256=installed_package_sha256,
        dependency_package_sha256=dependency_package_sha256,
        reset_existing_config=reject_existing,
    )

    def persist_install_config() -> None:
        nonlocal config_write_attempted
        if not config_updates:
            return
        config_write_attempted = True
        if not app_config.save_config(config_updates):
            raise RuntimeError("Failed to persist plugin installation state")

    def validate_promoted_dir() -> None:
        nonlocal installed_outcome, installed_state

        if activation_policy is not _PluginInstallActivationPolicy.DISABLE:
            # Persist the new package identity before discovery so stale or
            # orphaned configuration cannot project trust onto the new files.
            persist_install_config()
        _report_install_progress(
            progress_reporter,
            "scan",
            "Refreshing plugin registry",
            88.0,
        )
        manager.scan(persist_discovery=False)
        state = manager._require_package(plan.plugin_id)
        if not package_files.is_managed_plugin_manifest_path(
            plan.plugin_id,
            state.manifest.manifest_path,
        ) or (
            plan.package_sha256 is not None
            and package_identity_error(
                state.manifest, app_config.get_config().plugins.packages.get(plan.plugin_id)
            )
            is not None
        ):
            raise RuntimeError(
                "Plugin discovery did not resolve the newly published managed package"
            )

        state.enabled = enabled_after_swap
        state.trusted = activation_policy is not _PluginInstallActivationPolicy.DISABLE
        if activation_policy is _PluginInstallActivationPolicy.DISABLE:
            state.current_settings = {}
        if enabled_after_swap:
            _report_install_progress(
                progress_reporter,
                "activate",
                "Restoring enabled plugin connections",
                94.0,
            )
            state = manager.load_plugin(plan.plugin_id)

        installed_state = state
        installed_outcome = build_directory_install_outcome(
            manager,
            state,
            created_by_this_commit=created_by_this_commit,
        )

    def restore_previous_install() -> None:
        nonlocal state_restored
        state_restored = True
        manager.unload_plugin(plan.plugin_id)
        if config_write_attempted:
            restore_plugin_config(plan.plugin_id, snapshot.config)

        manager.scan(persist_discovery=False)
        previous_state = snapshot.package_state
        if previous_state is None:
            return

        restored_state = manager._require_package(plan.plugin_id)
        restored_state.enabled = previous_state.enabled
        restored_state.trusted = previous_state.trusted
        restored_state.healthy = previous_state.healthy
        restored_state.last_error = previous_state.last_error
        restored_state.current_settings = dict(previous_state.current_settings)
        if previous_state.loaded:
            manager.load_plugin(plan.plugin_id)

    try:
        if activation_policy is _PluginInstallActivationPolicy.DISABLE:
            persist_install_config()
        backup_dir = package_files.promote_staged_plugin_directory(
            staged_dir,
            plan.dest_dir,
            before_swap=(
                (lambda: manager.unload_plugin(plan.plugin_id)) if plan.dest_dir.exists() else None
            ),
            after_swap=validate_promoted_dir,
            after_rollback=restore_previous_install,
        )
    except BaseException:
        if config_write_attempted and not state_restored:
            restore_previous_install()
        raise
    if installed_state is None or installed_outcome is None:
        raise RuntimeError("Plugin installation completed without a package state")
    return installed_outcome, backup_dir


def build_directory_install_outcome(
    manager: PluginManager,
    state: PluginPackageState,
    *,
    created_by_this_commit: bool,
) -> PluginDirectoryInstallOutcome:
    """Freeze the published generation while the lifecycle lock is held."""

    plugin_dir = Path(state.manifest.plugin_dir).expanduser().resolve(strict=False)
    manifest_path = Path(state.manifest.manifest_path).expanduser().resolve(strict=False)
    destination_identity = directory_identity(plugin_dir)
    manifest_identity = path_identity(manifest_path)
    if destination_identity is None or manifest_identity is None:
        raise RuntimeError(
            f"Installed plugin generation disappeared during commit: {state.manifest.plugin_id}"
        )
    return PluginDirectoryInstallOutcome(
        state=state,
        created_by_this_commit=created_by_this_commit,
        plugin_dir=str(plugin_dir),
        manifest_path=str(manifest_path),
        destination_identity=destination_identity,
        manifest_identity=manifest_identity,
    )


def reuse_matching_registry_library(
    manager: PluginManager,
    plan: _PluginInstallPlan,
    *,
    install_origin: str,
    registry_source: str | None,
    registry_repo_url: str | None,
    installed_package_sha256: str | None,
    dependency_package_sha256: dict[str, str],
) -> PluginPackageState | None:
    """Reuse an identical library that another install committed first.

    Installation may reuse only the exact approved library contents. This
    check runs under the manager lifecycle lock, closing the race between a
    dependency-closure plan and its final package commit.
    """

    if plan.manifest.kind != "library" or install_origin != "registry":
        return None

    state = manager._package_states.get(plan.plugin_id)
    raw_configured = app_config.get_config().plugins.packages.get(plan.plugin_id)
    destination_exists = plan.dest_dir.exists()
    if state is None and raw_configured is None and not destination_exists:
        return None

    try:
        configured = (
            PluginSettings.model_validate(raw_configured) if raw_configured is not None else None
        )
        disk_manifest = manager._load_manifest(
            plan.dest_dir / "plugin.toml",
            source="external",
        )
    except Exception as exc:
        raise PluginDependencyValidationError(
            f"Installed dependency {plan.plugin_id} does not match the "
            "approved registry package; uninstall it before retrying"
        ) from exc

    valid = (
        state is not None
        and configured is not None
        and destination_exists
        and registry_source is not None
        and registry_repo_url is not None
        and plan.package_sha256 is not None
        and installed_package_sha256 is not None
        and state.manifest.kind == "library"
        and state.manifest.source == "external"
        and state.trusted
        and configured.trusted
        and configured.install_origin == "registry"
        and configured.registry_source == registry_source
        and configured.registry_repo_url == registry_repo_url
        and configured.package_sha256 == plan.package_sha256
        and configured.installed_package_sha256 == installed_package_sha256
        and configured.dependency_package_sha256 == dependency_package_sha256
        and package_identity_error(state.manifest, configured) is None
        and package_identity_error(disk_manifest, configured) is None
        and Path(state.manifest.plugin_dir).resolve(strict=False)
        == plan.dest_dir.resolve(strict=False)
    )
    if not valid:
        raise PluginDependencyValidationError(
            f"Installed dependency {plan.plugin_id} does not match the "
            "approved registry package; uninstall it before retrying"
        )

    manager._capture_plugin_dependencies(
        state.manifest,
        registry_source=registry_source,
        registry_repo_url=registry_repo_url,
        dependency_package_sha256=dependency_package_sha256,
    )
    return state


def resolve_enabled_after_swap(
    snapshot: _PluginInstallSnapshot,
    *,
    activation_policy: _PluginInstallActivationPolicy,
) -> bool:
    if activation_policy is _PluginInstallActivationPolicy.DISABLE:
        return False
    if (
        activation_policy is _PluginInstallActivationPolicy.PRESERVE_ENABLED
        and snapshot.config is None
    ):
        raise PluginRegistrySourceConflictError(
            "The installed plugin no longer has marketplace installation state"
        )
    return bool(snapshot.package_state and snapshot.package_state.enabled)


def build_install_config_updates(
    plan: _PluginInstallPlan,
    *,
    snapshot: _PluginInstallSnapshot,
    activation_policy: _PluginInstallActivationPolicy,
    official: bool | None,
    consented_capabilities: list[PluginCapability] | None,
    install_origin: str,
    registry_source: str | None,
    registry_repo_url: str | None,
    installed_package_sha256: str | None,
    dependency_package_sha256: dict[str, str],
    reset_existing_config: bool,
) -> dict[str, object]:
    prefix = f"plugins.packages.{plan.plugin_id}"
    if activation_policy is not _PluginInstallActivationPolicy.DISABLE:
        updates: dict[str, object] = {
            f"{prefix}.trusted": True,
            f"{prefix}.source": plan.manifest.source,
            f"{prefix}.manifest_path": str(plan.dest_dir / "plugin.toml"),
        }
    else:
        updates = {
            f"{prefix}.trusted": False,
            f"{prefix}.source": plan.manifest.source,
            f"{prefix}.manifest_path": str(plan.dest_dir / "plugin.toml"),
            f"{prefix}.official": False,
            f"{prefix}.consented_capabilities": [
                capability.model_dump(mode="json") for capability in (consented_capabilities or [])
            ],
        }

    if snapshot.config is None or reset_existing_config:
        updates[f"{prefix}.official"] = False
    if official is not None:
        updates[f"{prefix}.official"] = official
    if consented_capabilities is not None:
        updates[f"{prefix}.consented_capabilities"] = [
            capability.model_dump(mode="json") for capability in consented_capabilities
        ]
    updates[f"{prefix}.install_origin"] = install_origin
    updates[f"{prefix}.registry_source"] = registry_source
    updates[f"{prefix}.registry_repo_url"] = registry_repo_url
    updates[f"{prefix}.package_sha256"] = plan.package_sha256
    updates[f"{prefix}.installed_package_sha256"] = installed_package_sha256
    updates[f"{prefix}.dependency_package_sha256"] = dict(dependency_package_sha256)
    return updates


def restore_plugin_config(plugin_id: str, config: PluginSettings | None) -> None:
    prefix = f"plugins.packages.{plugin_id}"
    if config is None:
        if plugin_id not in app_config.get_config().plugins.packages:
            return
        if not app_config.delete_plugin_package(plugin_id):
            raise RuntimeError(f"Failed to restore plugin configuration: {plugin_id}")
        return
    else:
        updates = {
            f"{prefix}.{field_name}": value
            for field_name, value in config.model_dump(mode="json").items()
        }
    if not app_config.save_config(updates):
        raise RuntimeError(f"Failed to restore plugin configuration: {plugin_id}")
