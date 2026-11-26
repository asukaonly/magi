"""Benchmark test path setup."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

BACKEND_SRC = Path(__file__).resolve().parents[2] / "backend" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))


def pytest_configure(config: pytest.Config) -> None:
    """Keep import-time runtime initialization away from the developer's data."""
    runtime = tempfile.TemporaryDirectory(prefix="magi-benchmark-tests-")
    config.add_cleanup(runtime.cleanup)
    env = pytest.MonkeyPatch()
    config.add_cleanup(env.undo)
    env.setenv("MAGI_HOME", runtime.name)
    env.setenv("MAGI_SECRET_STORE", "memory")
