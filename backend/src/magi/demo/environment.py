"""Validate the single-use service envelope before importing any Magi stores."""

from __future__ import annotations

import os
from pathlib import Path


def prepare_worker() -> Path:
    """Refuse inherited profiles, arbitrary IPC paths and reused worker roots."""
    root = Path(os.environ["MAGI_HOME"])
    runtime = root / "runtime"
    socket = os.environ["MAGI_IPC_SOCKET"]
    if (
        not root.is_absolute()
        or not root.name.startswith("magi-demo-")
        or Path.cwd() != root
        or root != Path.home()
        or any(os.environ.get(name) != str(root) for name in ("TMPDIR", "TEMP", "TMP"))
        or root.resolve(strict=True) != root
        or runtime.resolve(strict=True) != runtime
        or set(root.iterdir()) != {runtime}
        or any(runtime.iterdir())
        or len(os.environ["MAGI_IPC_AUTH_TOKEN"].strip()) < 32
        or os.getppid() != int(os.environ["MAGI_SERVER_PARENT_PID"])
    ):
        raise RuntimeError("A new private sample root and supervisor are required")
    if os.name == "nt":
        host, _, port = socket.rpartition(":")
        if host != "127.0.0.1" or not 0 < int(port) <= 65535:
            raise RuntimeError("Invalid sample IPC address")
    elif socket != str(runtime / "ipc.sock") or any(
        p.stat().st_uid != os.geteuid() or p.stat().st_mode & 0o077 for p in (root, runtime)
    ):
        raise RuntimeError("Invalid sample IPC directory")
    data = root / "data"
    data.mkdir(mode=0o700, exist_ok=False)
    os.environ["MAGI_HOME"] = str(data)
    return root
