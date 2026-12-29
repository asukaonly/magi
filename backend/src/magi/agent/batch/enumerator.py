"""Expand a validated seed into deterministic, workspace-local file inputs."""
from __future__ import annotations

import fnmatch
import os
from pathlib import Path
from typing import Any, Iterator

from magi.utils.workspace_access import workspace_error
from magi_plugin_sdk.workspace_paths import is_sensitive_user_path, resolve_path_from_workspace


def scoped_seed(seed: dict[str, Any], workspace: str) -> dict[str, Any]:
    """Persist a canonical filesystem root that can also scope later workers."""
    if not isinstance(seed, dict) or seed.get("source") != "fs" or not seed.get("root"):
        raise ValueError("A filesystem seed and root are required")
    error = workspace_error("batch_create", {"seed_spec": seed}, workspace)
    if error:
        raise ValueError(error.message)
    root = Path(resolve_path_from_workspace(seed["root"], workspace=workspace)).resolve()
    if not root.is_dir():
        raise ValueError("The seed root must be an existing directory")
    return {**seed, "root": str(root)}


def enumerate_seed(seed_spec: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Expand a seed_spec into a lazy stream of opaque item-input dicts.
    Source is validated eagerly; the filesystem walk itself stays lazy."""
    source = seed_spec.get("source")
    if source == "fs":
        return _enumerate_fs(seed_spec)
    raise ValueError(f"unsupported seed source: {source!r}")


def _enumerate_fs(seed_spec: dict[str, Any]) -> Iterator[dict[str, Any]]:
    root = Path(str(seed_spec["root"])).expanduser()
    patterns = seed_spec.get("patterns") or ["*"]
    recursive = bool(seed_spec.get("recursive", True))
    if not root.exists():
        return
    for directory, dirs, files in os.walk(root):
        base = Path(directory)
        dirs[:] = sorted(
            name for name in dirs
            if recursive and not (base / name).is_symlink()
            and not is_sensitive_user_path(str(base / name), str(root))
        )
        for name in sorted(files):
            path = base / name
            if (
                any(fnmatch.fnmatch(name, pat) for pat in patterns)
                and not path.is_symlink() and path.is_file()
                and not is_sensitive_user_path(str(path), str(root))
            ):
                yield {"path": str(path)}
