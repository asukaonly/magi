from __future__ import annotations

import asyncio
import hashlib
import io
from pathlib import Path
import threading
import zipfile

from fastapi import FastAPI, UploadFile
from fastapi.testclient import TestClient
import pytest

from magi.api.routers import plugins_install_routes
from magi.api.routers.plugins_install_jobs import (
    PluginInstallJobCapacityError,
    PluginInstallJobConflictError,
)
from magi.api.routers.plugins import plugins_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.plugins.install_candidates import PluginInstallCandidateStore
from magi.plugins.manager import PluginManager


def _archive_bytes(
    *,
    plugin_id: str = "demo-plugin",
    kind: str = "plugin",
    with_icon: bool = False,
    depends_on: list[str] | None = None,
) -> bytes:
    icon_line = 'icon = "asset:assets/icon.png"\n' if with_icon else ""
    dependencies_line = (
        "depends_on = [" + ", ".join(f'"{dependency_id}"' for dependency_id in depends_on) + "]\n"
        if depends_on
        else ""
    )
    manifest = (
        '[plugin]\nprotocol_version = 2\nmin_sdk_version = "0.2.0"\nexecution_mode = "trusted_process"\n'
        f'id = "{plugin_id}"\n'
        'name = "Demo Plugin"\n'
        'version = "1.0.0"\n'
        'entry_module = "plugin"\n'
        'entry_class = "DemoPlugin"\n'
        f'kind = "{kind}"\n'
        f"{icon_line}"
        f"{dependencies_line}"
        "\n"
        "[[plugin.permissions.capabilities]]\n"
        'capability = "network"\n'
        'scope = ["example.com"]\n'
    )
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("demo/plugin.toml", manifest)
        bundle.writestr("demo/plugin.py", "class DemoPlugin:\n    pass\n")
        if with_icon:
            bundle.writestr("demo/assets/icon.png", b"\x89PNG\r\n\x1a\n")
    return archive.getvalue()


def _client(
    monkeypatch,
    tmp_path: Path,
    *,
    installed_plugin_id: str | None = None,
) -> tuple[TestClient, PluginInstallCandidateStore]:
    store = PluginInstallCandidateStore(tmp_path / "candidates")
    manager = PluginManager.__new__(PluginManager)
    manager._lifecycle_write_lock = threading.RLock()
    manager._package_states = (
        {installed_plugin_id: object()} if installed_plugin_id is not None else {}
    )
    monkeypatch.setattr(
        plugins_install_routes,
        "get_plugin_install_candidate_store",
        lambda: store,
    )
    monkeypatch.setattr(plugins_install_routes, "_require_plugin_manager", lambda: manager)
    app = FastAPI()
    app.include_router(
        _build_public_router(plugins_router, _PUBLIC_ROUTE_METHODS["plugins"]),
        prefix="/api/plugins",
    )
    return TestClient(app), store


def test_candidate_upload_uses_server_owned_path_and_returns_digest(monkeypatch, tmp_path):
    client, store = _client(monkeypatch, tmp_path)
    outside = tmp_path / "outside.zip"
    outside.write_bytes(b"keep")
    archive = _archive_bytes(with_icon=True)

    response = client.post(
        "/api/plugins/install/candidates",
        files={"file": ("../../outside.zip", archive, "application/zip")},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["archive_sha256"] == hashlib.sha256(archive).hexdigest()
    assert payload["manifest"]["plugin_id"] == "demo-plugin"
    assert payload["manifest"]["capabilities"][0]["capability"] == "network"
    candidate = store.get(payload["candidate_id"])
    assert candidate.original_filename == "outside.zip"
    assert candidate.archive_path.name == "archive.zip"
    assert candidate.archive_path.parent.parent == store.root_dir
    assert outside.read_bytes() == b"keep"
    import base64

    prefix, encoded = payload["manifest"]["icon"].split(",", 1)
    assert prefix == "data:image/png;base64"
    assert base64.b64decode(encoded) == b"\x89PNG\r\n\x1a\n"
    assert candidate.archive_path.read_bytes() == archive


@pytest.mark.asyncio
@pytest.mark.parametrize("pause_phase", ["before_register", "after_register"])
async def test_cancelled_candidate_upload_cleans_slow_registration(
    monkeypatch,
    tmp_path,
    pause_phase,
) -> None:
    store = PluginInstallCandidateStore(tmp_path / f"candidates-{pause_phase}")
    manager = PluginManager.__new__(PluginManager)
    manager._lifecycle_write_lock = threading.RLock()
    manager._package_states = {}
    original_register = store.register
    register_paused = threading.Event()
    release_register = threading.Event()
    register_finished = threading.Event()

    def slow_register(**kwargs):
        try:
            if pause_phase == "before_register":
                register_paused.set()
                assert release_register.wait(timeout=5)
            candidate = original_register(**kwargs)
            if pause_phase == "after_register":
                register_paused.set()
                assert release_register.wait(timeout=5)
            return candidate
        finally:
            register_finished.set()

    monkeypatch.setattr(
        plugins_install_routes,
        "get_plugin_install_candidate_store",
        lambda: store,
    )
    monkeypatch.setattr(
        plugins_install_routes,
        "_require_plugin_manager",
        lambda: manager,
    )
    monkeypatch.setattr(store, "register", slow_register)
    upload = UploadFile(
        filename="demo.zip",
        file=io.BytesIO(_archive_bytes()),
    )
    request_task = asyncio.create_task(
        plugins_install_routes.create_plugin_install_candidate(upload)
    )

    try:
        assert await asyncio.to_thread(register_paused.wait, 2)
        request_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request_task
    finally:
        release_register.set()

    assert await asyncio.to_thread(register_finished.wait, 2)
    assert store._records == {}
    assert store._reserved_until == {}
    assert list(store.root_dir.iterdir()) == []
    assert upload.file.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("pause_phase", ["reserve", "write"])
async def test_candidate_upload_keeps_loop_responsive_and_drains_cancelled_staging(
    monkeypatch, tmp_path, pause_phase
):
    _, store = _client(monkeypatch, tmp_path)
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()
    upload = UploadFile(filename="demo.zip", file=io.BytesIO(_archive_bytes()))

    def pause_disk_operation():
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5), "Request loop blocked while staging the archive"

    if pause_phase == "reserve":
        reserve = store.reserve_archive

        def delayed_reservation(suffix):
            reservation = reserve(suffix)
            pause_disk_operation()
            return reservation

        monkeypatch.setattr(store, "reserve_archive", delayed_reservation)
    else:
        open_file = Path.open

        def delayed_open(path, mode="r", *args, **kwargs):
            if path.name == "archive.zip" and mode == "xb":
                pause_disk_operation()
            return open_file(path, mode, *args, **kwargs)

        monkeypatch.setattr(Path, "open", delayed_open)

    request = asyncio.create_task(plugins_install_routes.create_plugin_install_candidate(upload))
    try:
        await asyncio.wait_for(started.wait(), 2)
        assert not request.done()
        request.cancel()
        await asyncio.sleep(0)
        request.cancel()
        await asyncio.sleep(0)
        assert not request.done()
        assert not upload.file.closed
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await request
        assert upload.file.closed
        assert not store._reserved_until
        assert not store._records
        assert list(store.root_dir.iterdir()) == []
    finally:
        release.set()
        await asyncio.gather(request, return_exceptions=True)


def test_candidate_upload_rejects_oversized_content_and_cleans_files(
    monkeypatch,
    tmp_path,
):
    client, store = _client(monkeypatch, tmp_path)
    monkeypatch.setattr(plugins_install_routes, "MAX_PLUGIN_ARCHIVE_UPLOAD_BYTES", 4)

    response = client.post(
        "/api/plugins/install/candidates",
        files={"file": ("demo.zip", b"12345", "application/zip")},
    )

    assert response.status_code == 413
    assert list(store.root_dir.iterdir()) == []


def test_candidate_upload_rejects_direct_library_package(monkeypatch, tmp_path):
    client, store = _client(monkeypatch, tmp_path)

    response = client.post(
        "/api/plugins/install/candidates",
        files={"file": ("library.zip", _archive_bytes(kind="library"), "application/zip")},
    )

    assert response.status_code == 400
    assert list(store.root_dir.iterdir()) == []


def test_candidate_upload_rejects_unbound_package_dependencies(
    monkeypatch,
    tmp_path,
) -> None:
    client, store = _client(monkeypatch, tmp_path)
    monkeypatch.setattr(
        plugins_install_routes.core_i18n,
        "t",
        lambda key, **_kwargs: key,
    )

    response = client.post(
        "/api/plugins/install/candidates",
        files={
            "file": (
                "dependent.zip",
                _archive_bytes(depends_on=["shared-library"]),
                "application/zip",
            )
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "plugins.errors.sideload_dependencies_unsupported"
    assert list(store.root_dir.iterdir()) == []


def test_candidate_upload_cannot_replace_an_installed_plugin(monkeypatch, tmp_path):
    client, store = _client(
        monkeypatch,
        tmp_path,
        installed_plugin_id="demo-plugin",
    )

    response = client.post(
        "/api/plugins/install/candidates",
        files={"file": ("demo.zip", _archive_bytes(), "application/zip")},
    )

    assert response.status_code == 409
    assert list(store.root_dir.iterdir()) == []


def test_candidate_upload_returns_busy_when_candidate_limit_is_full(
    monkeypatch,
    tmp_path,
):
    client, store = _client(monkeypatch, tmp_path)
    monkeypatch.setattr(store, "_max_candidates", 1)
    store.reserve_archive(".zip")

    response = client.post(
        "/api/plugins/install/candidates",
        files={"file": ("demo.zip", _archive_bytes(), "application/zip")},
    )

    assert response.status_code == 429


def test_discard_removes_candidate_bytes_and_preserves_unrelated_upload(monkeypatch, tmp_path):
    client, store = _client(monkeypatch, tmp_path)
    created = []
    archive = _archive_bytes()
    for _ in range(2):
        response = client.post(
            "/api/plugins/install/candidates",
            files={"file": ("demo.zip", archive, "application/zip")},
        )
        assert response.status_code == 200
        created.append(store.get(response.json()["candidate_id"]))
    removed, kept = created
    assert removed.archive_path.read_bytes() == kept.archive_path.read_bytes() == archive
    assert (
        client.delete(f"/api/plugins/install/candidates/{removed.candidate_id}").status_code == 200
    )
    assert (
        client.delete(f"/api/plugins/install/candidates/{removed.candidate_id}").status_code == 404
    )
    assert not removed.archive_path.parent.exists()
    assert store.get(kept.candidate_id).archive_path.read_bytes() == archive
    assert list(store.root_dir.iterdir()) == [kept.archive_path.parent]


def test_candidate_approval_binds_id_and_digest(monkeypatch, tmp_path):
    client, _store = _client(monkeypatch, tmp_path)
    captured: dict[str, str] = {}

    class _FakeJobs:
        async def start_candidate_install(self, candidate_id: str, *, expected_sha256: str):
            captured.update(
                candidate_id=candidate_id,
                expected_sha256=expected_sha256,
            )
            return {
                "job_id": "job-1",
                "operation": "upload",
                "plugin_id": "demo-plugin",
                "filename": "demo.zip",
                "status": "queued",
                "stage": "queued",
                "progress_pct": 0,
                "message": "Queued plugin installation",
                "logs": [],
                "created_at_ms": 1,
                "updated_at_ms": 1,
            }

    monkeypatch.setattr(plugins_install_routes, "plugin_install_jobs", _FakeJobs())
    digest = "a" * 64

    response = client.post(
        "/api/plugins/install/candidates/candidate-1/jobs",
        json={"expected_sha256": digest},
    )

    assert response.status_code == 200
    assert captured == {
        "candidate_id": "candidate-1",
        "expected_sha256": digest,
    }


@pytest.mark.parametrize(
    ("error", "expected_status", "expected_key"),
    [
        (
            PluginInstallJobCapacityError("internal capacity detail"),
            429,
            "plugins.errors.install_job_capacity",
        ),
        (
            PluginInstallJobConflictError("internal conflict detail"),
            409,
            "plugins.errors.install_job_conflict",
        ),
    ],
)
def test_candidate_job_admission_uses_stable_localized_errors(
    monkeypatch,
    tmp_path,
    error,
    expected_status,
    expected_key,
):
    client, _store = _client(monkeypatch, tmp_path)

    class _FakeJobs:
        async def start_candidate_install(self, _candidate_id: str, *, expected_sha256: str):
            _ = expected_sha256
            raise error

    monkeypatch.setattr(plugins_install_routes, "plugin_install_jobs", _FakeJobs())
    monkeypatch.setattr(
        plugins_install_routes.core_i18n,
        "t",
        lambda key, **_kwargs: key,
    )

    response = client.post(
        "/api/plugins/install/candidates/candidate-1/jobs",
        json={"expected_sha256": "a" * 64},
    )

    assert response.status_code == expected_status
    assert response.json()["detail"] == expected_key


@pytest.mark.parametrize(
    "path", ["/install/upload", "/install/upload/inspect", "/install/upload/jobs"]
)
def test_removed_upload_routes_are_unreachable(monkeypatch, tmp_path, path):
    client, store = _client(monkeypatch, tmp_path)
    assert client.post(f"/api/plugins{path}").status_code == 404
    assert not list(store.root_dir.iterdir())
