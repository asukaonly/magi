"""Shared runtime and packaging layout for the optional search binary."""

from __future__ import annotations

import os
import platform
import shutil
import sys
from pathlib import Path


def executable_name() -> str:
    return "rg.exe" if os.name == "nt" else "rg"


def platform_key() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("linux"):
        return "linux"
    return sys.platform


def architecture_key() -> str:
    machine = platform.machine().lower()
    if machine in {"amd64", "x86_64", "x64"}:
        return "x64"
    if machine in {"aarch64", "arm64"}:
        return "arm64"
    return machine or "unknown"


def _candidates(base: Path) -> list[Path]:
    executable = executable_name()
    platform_name = platform_key()
    arch_name = architecture_key()
    return [
        base / f"{platform_name}-{arch_name}" / executable,
        base / platform_name / executable,
        base / executable,
    ]


def resolve_executable(directory: str | None) -> str | None:
    """Return a bundled or system ripgrep executable path, if available."""
    for candidate in _candidates(Path(directory)) if directory else ():
        if candidate.is_file():
            return str(candidate)

    for name in ("rg", "ripgrep"):
        resolved = shutil.which(name)
        if resolved:
            return resolved
    return None
