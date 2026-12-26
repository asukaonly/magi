"""Launch policy shared by managed and bounded child processes."""

from __future__ import annotations

import os
from collections.abc import Sequence


def minimal_process_env() -> dict[str, str]:
    """Build a fresh baseline for child processes, without parent credentials or hooks."""
    keys = {"HOME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TMP", "TEMP"}
    if os.name == "nt":
        keys.update({
            "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "USERPROFILE",
            "PROGRAMDATA", "PROGRAMFILES", "LOCALAPPDATA", "APPDATA",
        })
    env = {key: os.environ[key] for key in keys if os.environ.get(key)}
    env["PATH"] = os.pathsep.join(
        entry for entry in os.get_exec_path() if os.path.isabs(entry)
    ) or os.defpath
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    if os.name != "nt" and not (env.get("LC_ALL") or env.get("LANG")):
        env.update(LC_ALL="C.UTF-8", LANG="C.UTF-8")
    return env


def validate_argv(command: str | Sequence[str]) -> None:
    """Require an executable while preserving every exact string argument."""
    if isinstance(command, str) or not command or not command[0]:
        raise ValueError("An executable is required")
    if any(not isinstance(part, str) or "\0" in part for part in command):
        raise ValueError("Process arguments must be strings without null bytes")


def validate_bounded_launch(
    *,
    command: str | Sequence[str],
    shell: bool,
    timeout: float | None,
    max_output_bytes: int,
    max_spill_bytes: int,
    terminate_grace_seconds: float,
) -> None:
    if shell:
        if not isinstance(command, str) or not command:
            raise ValueError("shell commands must be non-empty strings")
    else:
        validate_argv(command)
    if timeout is not None and timeout <= 0:
        raise ValueError("timeout must be greater than zero")
    if max_output_bytes < 0:
        raise ValueError("max_output_bytes must be non-negative")
    if max_spill_bytes < 0:
        raise ValueError("max_spill_bytes must be non-negative")
    if terminate_grace_seconds < 0:
        raise ValueError("terminate_grace_seconds must be non-negative")
