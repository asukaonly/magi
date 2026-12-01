"""Capture and revalidate package identities and dependency fingerprints."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from .. import config as app_config
from ..config import PluginSettings
from .contracts import PluginManifest
from .install_types import (
    PluginDependencyValidationError,
    PluginRegistrySourceConflictError,
    _PluginDependencyTarget,
    _PluginInstallPlan,
    _PluginInstallSnapshot,
    _PluginInstallTarget,
)
from .package_integrity import package_identity_error, package_install_record_error

if TYPE_CHECKING:
    from .manager import PluginManager


def assert_registry_update_source(
    plugin_id: str,
    expected_source: tuple[str, str],
) -> None:
    configured = app_config.get_config().plugins.packages.get(plugin_id)
    if isinstance(configured, dict):
        configured = PluginSettings.model_validate(configured)
    if (
        configured is None
        or configured.install_origin != "registry"
        or configured.registry_source != expected_source[0]
        or configured.registry_repo_url != expected_source[1]
    ):
        raise PluginRegistrySourceConflictError(
            "The installed plugin comes from a different source. "
            "Uninstall it before installing from this marketplace."
        )


def capture_plugin_install_target(
    manager: PluginManager,
    plan: _PluginInstallPlan,
    *,
    validate_dependencies: bool,
    registry_source: str | None,
    registry_repo_url: str | None,
    dependency_package_sha256: dict[str, str],
) -> _PluginInstallTarget:
    """Capture the package identity that a prepared install may replace."""

    state = manager._package_states.get(plan.plugin_id)
    dependency_targets = (
        manager._capture_plugin_dependencies(
            plan.manifest,
            registry_source=registry_source,
            registry_repo_url=registry_repo_url,
            dependency_package_sha256=dependency_package_sha256,
        )
        if validate_dependencies
        else ()
    )
    return _PluginInstallTarget(
        package_state=state,
        destination_identity=path_identity(plan.dest_dir),
        manifest_identity=path_identity(plan.dest_dir / "plugin.toml"),
        dependency_targets=dependency_targets,
    )


def assert_plugin_install_target_unchanged(
    manager: PluginManager,
    plan: _PluginInstallPlan,
    expected: _PluginInstallTarget,
    *,
    validate_dependencies: bool,
    registry_source: str | None,
    registry_repo_url: str | None,
    dependency_package_sha256: dict[str, str],
) -> None:
    current = manager._capture_plugin_install_target(
        plan,
        validate_dependencies=validate_dependencies,
        registry_source=registry_source,
        registry_repo_url=registry_repo_url,
        dependency_package_sha256=dependency_package_sha256,
    )
    dependencies_unchanged = len(current.dependency_targets) == len(
        expected.dependency_targets
    ) and all(
        current_dependency.plugin_id == expected_dependency.plugin_id
        and current_dependency.destination_identity == expected_dependency.destination_identity
        and current_dependency.manifest_identity == expected_dependency.manifest_identity
        and current_dependency.registry_source == expected_dependency.registry_source
        and current_dependency.registry_repo_url == expected_dependency.registry_repo_url
        and current_dependency.package_sha256 == expected_dependency.package_sha256
        for current_dependency, expected_dependency in zip(
            current.dependency_targets,
            expected.dependency_targets,
            strict=True,
        )
    )
    if (
        current.package_state is not expected.package_state
        or current.destination_identity != expected.destination_identity
        or current.manifest_identity != expected.manifest_identity
        or not dependencies_unchanged
    ):
        raise ValueError(
            f"Plugin install target changed while the package was being prepared: {plan.plugin_id}"
        )


def capture_plugin_dependencies(
    manager: PluginManager,
    manifest: PluginManifest,
    *,
    registry_source: str | None,
    registry_repo_url: str | None,
    dependency_package_sha256: dict[str, str],
    verify_contents: bool = True,
) -> tuple[_PluginDependencyTarget, ...]:
    """Capture library ownership, checking published bytes only for installation.

    Runtime imports permit local edits. Install transactions still verify
    exact contents before reusing or replacing an approved dependency.
    """

    targets: list[_PluginDependencyTarget] = []
    visiting: set[str] = set()
    resolved: dict[str, tuple[str, str, str]] = {}
    validate_package = package_identity_error if verify_contents else package_install_record_error

    def capture(
        consumer: PluginManifest,
        *,
        source: str | None,
        repo_url: str | None,
        expected_package_sha256: dict[str, str],
    ) -> None:
        dependency_ids = list(consumer.depends_on)
        if not dependency_ids:
            if expected_package_sha256:
                raise PluginDependencyValidationError(
                    f"Plugin {consumer.plugin_id} has unexpected dependency provenance"
                )
            return
        if consumer.source != "builtin" and (
            source is None
            or repo_url is None
            or set(expected_package_sha256) != set(dependency_ids)
        ):
            raise PluginDependencyValidationError(
                f"Plugin {consumer.plugin_id} has incomplete registry dependency provenance"
            )

        for dependency_id in dependency_ids:
            if dependency_id in visiting:
                raise PluginDependencyValidationError(
                    f"Cyclic plugin dependency detected involving {dependency_id}"
                )
            state = manager._package_states.get(dependency_id)
            if state is None:
                raise PluginDependencyValidationError(
                    f"Plugin {consumer.plugin_id} depends on missing package: {dependency_id}"
                )
            dependency_dir = Path(state.manifest.plugin_dir)
            if state.manifest.kind != "library" or not dependency_dir.is_dir():
                raise PluginDependencyValidationError(
                    f"Plugin dependency {dependency_id} must be an installed library package"
                )
            manifest_path = (
                Path(state.manifest.manifest_path)
                if state.manifest.manifest_path
                else dependency_dir / "plugin.toml"
            )

            if consumer.source == "builtin":
                if state.manifest.source != "builtin":
                    raise PluginDependencyValidationError(
                        f"Builtin plugin {consumer.plugin_id} cannot use an external dependency"
                    )
                configured: PluginSettings | None = None
                expectation = ("builtin", "builtin", "builtin")
                target = _PluginDependencyTarget(
                    plugin_id=dependency_id,
                    package_state=state,
                    destination_identity=path_identity(dependency_dir),
                    manifest_identity=path_identity(manifest_path),
                    registry_source="builtin",
                    registry_repo_url="builtin",
                    package_sha256="builtin",
                )
            else:
                raw_configured = app_config.get_config().plugins.packages.get(dependency_id)
                configured = (
                    PluginSettings.model_validate(raw_configured)
                    if raw_configured is not None
                    else None
                )
                expected_digest = expected_package_sha256[dependency_id]
                expectation = (source or "", repo_url or "", expected_digest)
                if (
                    configured is None
                    or not state.trusted
                    or not configured.trusted
                    or configured.install_origin != "registry"
                    or configured.registry_source != source
                    or configured.registry_repo_url != repo_url
                    or configured.package_sha256 != expected_digest
                    or validate_package(state.manifest, configured) is not None
                ):
                    raise PluginDependencyValidationError(
                        f"Installed dependency {dependency_id} does not match the "
                        "approved registry package; uninstall it before retrying"
                    )
                target = _PluginDependencyTarget(
                    plugin_id=dependency_id,
                    package_state=state,
                    destination_identity=path_identity(dependency_dir),
                    manifest_identity=path_identity(manifest_path),
                    registry_source=configured.registry_source,
                    registry_repo_url=configured.registry_repo_url,
                    package_sha256=configured.package_sha256,
                )

            previous_expectation = resolved.get(dependency_id)
            if previous_expectation is not None:
                if previous_expectation != expectation:
                    raise PluginDependencyValidationError(
                        f"Plugin dependency {dependency_id} has conflicting provenance"
                    )
                continue

            targets.append(target)
            visiting.add(dependency_id)
            try:
                capture(
                    state.manifest,
                    source=(configured.registry_source if configured is not None else None),
                    repo_url=(configured.registry_repo_url if configured is not None else None),
                    expected_package_sha256=(
                        dict(configured.dependency_package_sha256) if configured is not None else {}
                    ),
                )
            finally:
                visiting.discard(dependency_id)
            resolved[dependency_id] = expectation

    capture(
        manifest,
        source=registry_source,
        repo_url=registry_repo_url,
        expected_package_sha256=dependency_package_sha256,
    )
    return tuple(targets)


def path_identity(path: Path) -> tuple[int, int, int, int] | None:
    try:
        metadata = path.stat(follow_symlinks=False)
    except FileNotFoundError:
        return None
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_size,
        metadata.st_mtime_ns,
    )


def snapshot_install_state(manager: PluginManager, plugin_id: str) -> _PluginInstallSnapshot:
    state = manager._package_states.get(plugin_id)
    package_state = state.model_copy(deep=True) if state is not None else None
    configured = app_config.get_config().plugins.packages.get(plugin_id)
    config_snapshot = (
        PluginSettings.model_validate(configured).model_copy(deep=True)
        if configured is not None
        else None
    )
    return _PluginInstallSnapshot(package_state=package_state, config=config_snapshot)


def directory_identity(path: Path) -> tuple[int, int] | None:
    try:
        metadata = path.stat(follow_symlinks=False)
    except FileNotFoundError:
        return None
    return metadata.st_dev, metadata.st_ino
