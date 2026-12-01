"""Identities, plans and outcomes for managed plugin installation."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from ..config import PluginSettings
from .contracts import PluginManifest, PluginPackageState
from .provisional_dependencies import (
    DirectoryIdentity,
    PathIdentity,
)


class PluginDependencyValidationError(ValueError):
    """Raised when an installed package cannot satisfy a plugin dependency."""


class PluginPackageConflictError(ValueError):
    """Raised when an install would replace an existing package."""


class PluginRegistrySourceConflictError(ValueError):
    """Raised when a registry update does not match the installed source."""


class PluginInstallRollbackError(RuntimeError):
    """An upgrade could not restore its previous state; retain recovery evidence."""


class _PluginInstallActivationPolicy(str, Enum):
    """Define how a committed package should enter the runtime."""

    ENABLE = "enable"
    DISABLE = "disable"
    PRESERVE_ENABLED = "preserve_enabled"


@dataclass(frozen=True)
class _PluginInstallPlan:
    manifest: PluginManifest
    plugin_id: str
    source_dir: Path
    dest_dir: Path
    package_sha256: str | None


@dataclass(frozen=True)
class _PluginInstallSnapshot:
    package_state: PluginPackageState | None
    config: PluginSettings | None


@dataclass(frozen=True)
class _PluginInstallTarget:
    package_state: PluginPackageState | None
    destination_identity: tuple[int, int, int, int] | None
    manifest_identity: tuple[int, int, int, int] | None
    dependency_targets: tuple["_PluginDependencyTarget", ...] = ()


@dataclass(frozen=True)
class _PluginDependencyTarget:
    plugin_id: str
    package_state: PluginPackageState
    destination_identity: tuple[int, int, int, int] | None
    manifest_identity: tuple[int, int, int, int] | None
    registry_source: str
    registry_repo_url: str
    package_sha256: str


@dataclass(frozen=True)
class PluginArchiveInspection:
    """Manifest and complete content identity for one safely extracted archive."""

    manifest: PluginManifest
    package_sha256: str


@dataclass(frozen=True)
class PluginDirectoryInstallOutcome:
    """Result metadata captured by the lifecycle-locked package commit."""

    state: PluginPackageState
    created_by_this_commit: bool
    plugin_dir: str
    manifest_path: str
    destination_identity: DirectoryIdentity
    manifest_identity: PathIdentity
