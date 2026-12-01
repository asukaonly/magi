"""Install, inspect and remove managed plugin packages."""

from __future__ import annotations

import logging
import tempfile
from collections.abc import Callable
from pathlib import Path

from .. import config as app_config
from ..config import PluginSettings
from . import package_files
from .contracts import PluginCapability, PluginManifest, PluginPackageState
from .dependency_installation import (
    InstallProgressReporter,
    PluginDependencyWorkflowBudget,
    install_plugin_dependencies,
)
from .icon_assets import resolve_plugin_icon
from .install_types import (
    PluginArchiveInspection,
    PluginDependencyValidationError,
    PluginDirectoryInstallOutcome,
    PluginPackageConflictError,
    _PluginDependencyTarget,
    _PluginInstallActivationPolicy,
    _PluginInstallPlan,
)
from .library_upgrade_plan import RegistryInstallPlan
from .operation_execution import serialize_plugin_archive_operation
from .package_identity import (
    compute_package_sha256,
    verify_package_sha256,
)
from .package_preconditions import (
    capture_plugin_dependencies,
)
from .package_publication import (
    replace_plugin_package,
)
from .package_removal import (
    remove_provisional_registry_library,
    uninstall_plugin,
)
from .package_staging import (
    _extract_archive_manifest,
    _find_directory_manifest,
    _prepare_user_plugins_root,
    _report_install_progress,
    _resolve_plugin_destination,
)
from .provisional_dependencies import (
    ProvisionalLibraryReceipt,
)
from .registry_client import PluginRegistrySnapshot
from .registry_transaction import (
    install_coordinated_registry_plan,
)

logger = logging.getLogger(__name__)


class PluginInstallationMixin:
    """Install and uninstall user plugin packages."""

    _package_states: dict[str, PluginPackageState]

    def _load_manifest(self, manifest_path: Path, *, source: str) -> PluginManifest:
        raise NotImplementedError

    def _require_package(self, plugin_id: str) -> PluginPackageState:
        raise NotImplementedError

    def get_package(self, plugin_id: str) -> PluginPackageState | None:
        raise NotImplementedError

    def scan(self, *, persist_discovery: bool = True) -> list[PluginPackageState]:
        raise NotImplementedError

    def load_plugin(self, plugin_id: str) -> PluginPackageState:
        raise NotImplementedError

    def unload_plugin(self, plugin_id: str) -> None:
        raise NotImplementedError

    @serialize_plugin_archive_operation
    def install_coordinated_registry_plan(
        self,
        review: RegistryInstallPlan,
        *,
        prepared: dict[str, Path],
        snapshot: PluginRegistrySnapshot,
        validate_approval: Callable[[], None],
        check_cancelled: Callable[[], None],
        workflow_budget: PluginDependencyWorkflowBudget,
        progress_reporter: InstallProgressReporter | None = None,
    ) -> PluginPackageState:
        return install_coordinated_registry_plan(
            self,
            review,
            prepared=prepared,
            snapshot=snapshot,
            validate_approval=validate_approval,
            check_cancelled=check_cancelled,
            workflow_budget=workflow_budget,
            progress_reporter=progress_reporter,
        )

    @serialize_plugin_archive_operation
    def install_plugin_from_archive(
        self,
        archive_path: Path,
        *,
        expected_package_sha256: str,
        consented_capabilities: list[PluginCapability],
        progress_reporter: InstallProgressReporter | None = None,
    ) -> PluginPackageState:
        """Install a plugin from a .tar.gz or .zip archive.

        The archive must contain a ``plugin.toml`` at the top level or
        inside exactly one subdirectory. The plugin is extracted into
        ``~/.magi/plugins/<plugin_id>/``.
        """
        user_root = _prepare_user_plugins_root()
        logger.info("Installing plugin from archive", extra={"archive_path": str(archive_path)})
        _report_install_progress(
            progress_reporter,
            "extract",
            "Extracting plugin archive",
            18.0,
        )

        with tempfile.TemporaryDirectory(prefix="magi-plugin-install-") as tmp:
            tmp_path = Path(tmp)
            manifest_file = _extract_archive_manifest(archive_path, tmp_path)
            plan = self._build_install_plan(
                manifest_file,
                user_root,
                install_origin="upload",
                expected_package_sha256=expected_package_sha256,
            )
            self._reject_sideload_overwrite(plan)
            self._log_install_plan(plan, message="Installing external plugin package")
            outcome = replace_plugin_package(
                self,
                plan,
                progress_reporter=progress_reporter,
                stage_message="Validating staged plugin package",
                activation_policy=_PluginInstallActivationPolicy.DISABLE,
                consented_capabilities=consented_capabilities,
                install_origin="upload",
                reject_existing=True,
            )

        logger.info("Installed plugin from archive", extra={"plugin_id": plan.plugin_id})
        _report_install_progress(progress_reporter, "completed", "Plugin package installed", 100.0)
        return outcome.state

    @serialize_plugin_archive_operation
    def inspect_plugin_archive(self, archive_path: Path) -> PluginArchiveInspection:
        """Extract + read plugin.toml from an archive WITHOUT installing or
        persisting anything. Used to surface declared capabilities for the
        pre-install consent step (sideload)."""
        with tempfile.TemporaryDirectory(prefix="magi-plugin-inspect-") as tmp:
            tmp_path = Path(tmp)
            package_files.extract_plugin_archive(archive_path, tmp_path)
            manifest_file = package_files.find_plugin_manifest_in_tree(tmp_path)
            if manifest_file is None:
                raise ValueError("Archive does not contain a plugin.toml")
            package_sha256 = compute_package_sha256(
                manifest_file.parent,
            )
            manifest = self._load_manifest(manifest_file, source="external")
            self._reject_unmanaged_package_dependencies(
                manifest,
                install_origin="upload",
            )
            return PluginArchiveInspection(
                manifest=manifest.model_copy(
                    update={
                        "icon": resolve_plugin_icon(manifest.icon, manifest_file.parent),
                    }
                ),
                package_sha256=package_sha256,
            )

    def install_plugin_from_directory(
        self,
        source_dir: Path,
        *,
        progress_reporter: InstallProgressReporter | None = None,
        official: bool | None = None,
        consented_capabilities: list[PluginCapability] | None = None,
        install_origin: str = "local",
        registry_source: str | None = None,
        registry_repo_url: str | None = None,
        package_sha256: str | None = None,
        dependency_package_sha256: dict[str, str] | None = None,
        dependency_workflow_budget: PluginDependencyWorkflowBudget | None = None,
        reject_existing: bool = False,
        expected_registry_update_source: tuple[str, str] | None = None,
        install_outcome_reporter: Callable[[PluginDirectoryInstallOutcome], None] | None = None,
    ) -> PluginPackageState:
        """Install a plugin from a local directory containing a plugin.toml."""
        if install_origin != "registry":
            reject_existing = True
        _report_install_progress(
            progress_reporter,
            "validate",
            "Validating plugin manifest",
            38.0,
        )
        manifest_file = _find_directory_manifest(source_dir)
        plan = self._build_install_plan(
            manifest_file,
            _prepare_user_plugins_root(),
            install_origin=install_origin,
            expected_package_sha256=package_sha256,
        )
        self._log_install_plan(plan, message="Installing plugin from directory")
        activation_policy = (
            _PluginInstallActivationPolicy.PRESERVE_ENABLED
            if expected_registry_update_source is not None
            else _PluginInstallActivationPolicy.ENABLE
            if install_origin == "registry"
            else _PluginInstallActivationPolicy.DISABLE
        )
        outcome = replace_plugin_package(
            self,
            plan,
            progress_reporter=progress_reporter,
            stage_message="Preparing staged plugin package",
            activation_policy=activation_policy,
            official=official,
            consented_capabilities=consented_capabilities,
            install_origin=install_origin,
            registry_source=registry_source,
            registry_repo_url=registry_repo_url,
            dependency_package_sha256=dependency_package_sha256,
            dependency_workflow_budget=dependency_workflow_budget,
            reject_existing=reject_existing,
            expected_registry_update_source=expected_registry_update_source,
        )
        if install_outcome_reporter is not None:
            install_outcome_reporter(outcome)

        if plan.manifest.kind == "library":
            logger.info("Installed library package", extra={"plugin_id": plan.plugin_id})
        elif outcome.state.enabled:
            logger.info("Installed and enabled plugin", extra={"plugin_id": plan.plugin_id})
        else:
            logger.info("Installed disabled plugin", extra={"plugin_id": plan.plugin_id})
        _report_install_progress(progress_reporter, "completed", "Plugin package installed", 100.0)
        return outcome.state

    def _build_install_plan(
        self,
        manifest_file: Path,
        user_root: Path,
        *,
        install_origin: str,
        expected_package_sha256: str | None = None,
    ) -> _PluginInstallPlan:
        manifest = self._load_manifest(manifest_file, source="external")
        plugin_id = manifest.plugin_id
        self._reject_builtin_overwrite(plugin_id)
        if install_origin != "registry":
            self._reject_host_reserved_package_id(plugin_id)
        package_sha256: str | None = None
        if install_origin in {"registry", "upload"}:
            if expected_package_sha256 is None:
                raise ValueError("Managed plugin packages require a complete content digest")
            verify_package_sha256(
                manifest_file.parent,
                expected_package_sha256,
            )
            package_sha256 = expected_package_sha256
        else:
            package_sha256 = compute_package_sha256(manifest_file.parent)
        return _PluginInstallPlan(
            manifest=manifest,
            plugin_id=plugin_id,
            source_dir=manifest_file.parent,
            dest_dir=_resolve_plugin_destination(user_root, plugin_id),
            package_sha256=package_sha256,
        )

    def _reject_builtin_overwrite(self, plugin_id: str) -> None:
        existing = self.get_package(plugin_id)
        if existing is not None and existing.manifest.source == "builtin":
            raise ValueError(f"Cannot overwrite builtin plugin: {plugin_id}")

    @staticmethod
    def _reject_host_reserved_package_id(plugin_id: str) -> None:
        configured = app_config.get_config().plugins.packages.get(plugin_id)
        if isinstance(configured, dict):
            configured = PluginSettings.model_validate(configured)
        if configured is not None and configured.source == "builtin":
            raise PluginPackageConflictError(
                f"Cannot replace an installed plugin package: {plugin_id}"
            )

    @staticmethod
    def _reject_unmanaged_package_dependencies(
        manifest: PluginManifest,
        *,
        install_origin: str,
    ) -> None:
        if manifest.depends_on and install_origin != "registry":
            raise PluginDependencyValidationError(
                "Plugins with package dependencies must be installed from the marketplace"
            )

    def _reject_sideload_overwrite(self, plan: _PluginInstallPlan) -> None:
        if self.get_package(plan.plugin_id) is not None or plan.dest_dir.exists():
            raise PluginPackageConflictError(
                f"Cannot replace an installed plugin package: {plan.plugin_id}"
            )

    def _log_install_plan(self, plan: _PluginInstallPlan, *, message: str) -> None:
        logger.info(
            message,
            extra={
                "plugin_id": plan.plugin_id,
                "source_dir": str(plan.source_dir),
                "dest_dir": str(plan.dest_dir),
                "dependency_count": len(plan.manifest.dependencies),
            },
        )

    def _capture_plugin_dependencies(
        self,
        manifest: PluginManifest,
        *,
        registry_source: str | None,
        registry_repo_url: str | None,
        dependency_package_sha256: dict[str, str],
        verify_contents: bool = True,
    ) -> tuple[_PluginDependencyTarget, ...]:
        return capture_plugin_dependencies(
            self,
            manifest,
            registry_source=registry_source,
            registry_repo_url=registry_repo_url,
            dependency_package_sha256=dependency_package_sha256,
            verify_contents=verify_contents,
        )

    def _install_staged_dependencies(
        self,
        staged_dir: Path,
        *,
        progress_reporter: InstallProgressReporter | None,
        workflow_budget: PluginDependencyWorkflowBudget | None = None,
    ) -> None:
        new_manifest = self._load_manifest(staged_dir / "plugin.toml", source="external")
        if not new_manifest.dependencies:
            return
        if progress_reporter is None:
            self._install_dependencies(
                new_manifest.dependencies,
                staged_dir,
                workflow_budget=workflow_budget,
            )
            return
        self._install_dependencies(
            new_manifest.dependencies,
            staged_dir,
            progress_reporter=progress_reporter,
            workflow_budget=workflow_budget,
        )

    def remove_provisional_registry_library(
        self,
        receipt: ProvisionalLibraryReceipt,
    ) -> Path | None:
        return remove_provisional_registry_library(
            self,
            receipt,
        )

    def uninstall_plugin(self, plugin_id: str) -> list[str]:
        return uninstall_plugin(
            self,
            plugin_id,
        )

    def check_installed_version(self, plugin_id: str) -> str | None:
        """Return the installed version of a plugin, or None if not installed."""
        state = self.get_package(plugin_id)
        if state is None:
            return None
        return state.manifest.version

    @staticmethod
    def _install_dependencies(
        dependencies: list[str],
        plugin_dir: Path,
        *,
        progress_reporter: InstallProgressReporter | None = None,
        workflow_budget: PluginDependencyWorkflowBudget | None = None,
    ) -> None:
        install_plugin_dependencies(
            dependencies,
            plugin_dir,
            progress_reporter=progress_reporter,
            workflow_budget=workflow_budget,
        )
