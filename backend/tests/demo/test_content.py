"""The edition can only come from fixed build resources and a fresh, private worker."""

import json
import os
from pathlib import Path
import shutil
import sys

import pytest

from magi.demo.content import load_edition
from magi.demo.environment import prepare_worker
from magi.utils.demo_resources import EDITION_DIR, EDITION_FILES
from magi.utils.sidecar_build import build_packaged_data_entries


def test_bundled_edition_is_complete_and_does_not_fall_back(tmp_path, monkeypatch):
    expected = load_edition()
    bundle = tmp_path.resolve()
    root = bundle / EDITION_DIR
    for asset, destination in build_packaged_data_entries():
        folder = bundle / destination
        if folder.is_relative_to(root):
            folder.mkdir(parents=True, exist_ok=True)
            shutil.copy(asset, folder)
    assert {f.relative_to(root).as_posix() for f in root.rglob("*") if f.is_file()} == set(
        EDITION_FILES
    )
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setenv("MAGI_HOME", str(Path(__file__).resolve().parents[3]))
    assert load_edition() == expected
    assert all("shot" not in row for row in expected.records)
    path = root / "turns.json"
    path.write_text(json.dumps([]))
    with pytest.raises(ValueError, match="conversation"):
        load_edition()
    path.unlink()
    with pytest.raises(FileNotFoundError):
        load_edition()
    with pytest.raises(ValueError, match="demo content"):
        build_packaged_data_entries(repo_root=bundle)


def test_worker_rejects_existing_home_or_external_paths(tmp_path: Path, monkeypatch):
    root = tmp_path.resolve() / "magi-demo-example"
    root.mkdir(mode=0o700)
    runtime = root / "runtime"
    runtime.mkdir(mode=0o700)
    monkeypatch.chdir(root)
    for key in ("HOME", "MAGI_HOME", "TMPDIR", "TEMP", "TMP", "USERPROFILE"):
        monkeypatch.setenv(key, str(root))
    monkeypatch.setenv("MAGI_SERVER_PARENT_PID", str(os.getppid()))
    monkeypatch.setenv("MAGI_IPC_AUTH_TOKEN", "x" * 64)
    monkeypatch.setenv("MAGI_IPC_SOCKET", "invalid")
    with pytest.raises(RuntimeError):
        prepare_worker()
    socket = "127.0.0.1:50000" if os.name == "nt" else str(runtime / "ipc.sock")
    monkeypatch.setenv("MAGI_IPC_SOCKET", socket)
    monkeypatch.setenv("TMPDIR", str(root.parent))
    with pytest.raises(RuntimeError):
        prepare_worker()
    monkeypatch.setenv("TMPDIR", str(root))
    canary = root / "profile"
    canary.write_bytes(b"original")
    with pytest.raises(RuntimeError):
        prepare_worker()
    assert canary.read_bytes() == b"original"
    assert not (root / "data").exists()
    canary.unlink()
    assert prepare_worker() == root
    assert Path(os.environ["MAGI_HOME"]) == root / "data"
    with pytest.raises(RuntimeError):
        prepare_worker()
