"""Resolve staging locations and report progress during package installation."""

from pathlib import Path

from . import package_files
from .dependency_installation import InstallProgressReporter


def _report_install_progress(
    reporter: InstallProgressReporter | None,
    stage: str,
    message: str,
    progress_pct: float | None = None,
) -> None:
    if reporter is not None:
        reporter(stage, message, progress_pct)


def _prepare_user_plugins_root() -> Path:
    user_root = package_files.user_plugins_root()
    user_root.mkdir(parents=True, exist_ok=True)
    return user_root


def _extract_archive_manifest(archive_path: Path, tmp_path: Path) -> Path:
    package_files.extract_plugin_archive(archive_path, tmp_path)
    manifest_file = package_files.find_plugin_manifest_in_tree(tmp_path)
    if manifest_file is None:
        raise ValueError("Archive does not contain a plugin.toml")
    return manifest_file


def _find_directory_manifest(source_dir: Path) -> Path:
    manifest_file = package_files.find_plugin_manifest_in_tree(source_dir)
    if manifest_file is None:
        raise ValueError("Directory does not contain a plugin.toml")
    return manifest_file


def _resolve_plugin_destination(user_root: Path, plugin_id: str) -> Path:
    """Resolve one install target and keep it inside the user plugin root."""

    resolved_root = user_root.expanduser().resolve(strict=False)
    destination = (resolved_root / plugin_id).resolve(strict=False)
    if destination == resolved_root or not destination.is_relative_to(resolved_root):
        raise ValueError("Plugin install destination must remain inside the user plugin root")
    return destination
