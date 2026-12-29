"""Integration tests for /api/code_agent endpoints."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from magi.tools.code_agent.settings import CodeAgentSettings
from magi.api.routers.code_agent import code_agent_router
from magi.api.routes import _build_public_router, _PUBLIC_ROUTE_METHODS


@pytest.fixture
def isolated_magi_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "magi_home"
    home.mkdir()
    monkeypatch.setenv("MAGI_HOME", str(home))
    return home


@pytest.fixture
def client(isolated_magi_home: Path) -> TestClient:
    app = FastAPI()
    app.include_router(_build_public_router(code_agent_router, _PUBLIC_ROUTE_METHODS["code_agent"]), prefix="/api/code_agent")
    return TestClient(app)


@pytest.mark.parametrize("refresh", ["force", "rescan"])
def test_probe_routes_reuse_cache_until_explicit_refresh(client, monkeypatch, refresh):
    import time
    from unittest.mock import Mock
    from magi.tools.code_agent import probe
    from magi.tools.code_agent.contracts import ProbeResult

    now = int(time.time() * 1000)
    stale_detection = {
        name: ProbeResult(name=name, installed=False, binary_path=None, version=None, detected_at=now, error="Not installed")
        for name in ("claude_code", "codex")
    }
    probe.save_probe_cache(stale_detection, CodeAgentSettings())
    fresh_detection = {
        "claude_code": ProbeResult(
            name="claude_code",
            installed=True,
            binary_path="/test/claude",
            version=None,
            detected_at=now,
            error="Version probe timed out",
        ),
        "codex": ProbeResult(
            name="codex",
            installed=True,
            binary_path="/test/codex",
            version="1.2.3",
            error=None,
            detected_at=now,
        ),
    }
    detect = Mock(side_effect=lambda name, **kwargs: fresh_detection[name])
    monkeypatch.setattr(probe, "probe_one", detect)
    cached = client.get("/api/code_agent/probe")
    assert cached.status_code == 200
    assert cached.json() == {
        "results": {name: result.model_dump() for name, result in stale_detection.items()}
    }
    detect.assert_not_called()
    changed = (
        client.get("/api/code_agent/probe", params={"force": True})
        if refresh == "force"
        else client.post("/api/code_agent/rescan")
    )
    assert changed.status_code == 200
    expected = {"results": {name: result.model_dump() for name, result in fresh_detection.items()}}
    assert changed.json() == expected
    assert [call.args for call in detect.call_args_list] == [("claude_code",), ("codex",)]
    assert client.get("/api/code_agent/probe").json() == expected
    assert detect.call_count == 2
    assert probe.load_probe_cache(CodeAgentSettings()) == fresh_detection


def test_settings_require_revision_and_concurrent_edits_have_one_winner(client: TestClient) -> None:
    from concurrent.futures import ThreadPoolExecutor

    body = {"level": "user", "patch": {"auto_apply": True}}
    assert client.patch("/api/code_agent/settings", json=body).status_code == 428
    body["expected_revision"] = client.get("/api/code_agent/settings").json()["revision"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(client.patch, "/api/code_agent/settings", json={**body, "patch": patch})
                    for patch in ({"auto_apply": True}, {"enabled": False})]
        responses = [request.result() for request in requests]
    assert sorted(response.status_code for response in responses) == [200, 409]
    receipt = next(response.json() for response in responses if response.status_code == 200)
    assert client.get("/api/code_agent/settings").json() == receipt


def test_project_revision_includes_hidden_user_changes_and_guards_reset(
    client: TestClient, tmp_path: Path
) -> None:
    import tomllib
    from magi.tools.code_agent.settings_writer import write_user_settings

    workspace = tmp_path / "ws"
    write_user_settings({"default_adapter": "auto"})
    before = client.get("/api/code_agent/settings", params={"workspace": str(workspace)}).json()
    patched = client.patch(
        "/api/code_agent/settings",
        json={
            "level": "project",
            "workspace": str(workspace),
            "patch": {"default_adapter": "codex"},
            "expected_revision": before["revision"],
        },
    )
    assert patched.status_code == 200
    project_file = workspace / ".magi" / "code_agent.toml"
    assert tomllib.loads(project_file.read_text()) == {"default_adapter": "codex"}
    assert patched.json()["settings"]["default_adapter"] == "codex"
    first = client.get("/api/code_agent/settings", params={"workspace": str(workspace)}).json()
    write_user_settings({"default_adapter": "claude_code"})
    second = client.get("/api/code_agent/settings", params={"workspace": str(workspace)}).json()
    assert second["settings"] == first["settings"]
    assert second["revision"] != first["revision"]
    reset = {
        "level": "project",
        "workspace": str(workspace),
        "expected_revision": first["revision"],
    }
    assert client.post("/api/code_agent/settings/reset", json=reset).status_code == 409
    assert (workspace / ".magi" / "code_agent.toml").exists()
    reset["expected_revision"] = second["revision"]
    receipt = client.post("/api/code_agent/settings/reset", json=reset)
    assert receipt.status_code == 200
    assert receipt.json()["settings"]["default_adapter"] == "claude_code"

    assert not project_file.exists()
    assert (
        client.get("/api/code_agent/settings", params={"workspace": str(workspace)}).json()
        == receipt.json()
    )


def test_patch_user_settings(client: TestClient, tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    baseline = client.get("/api/code_agent/settings", params={"workspace": str(workspace)})
    assert baseline.status_code == 200
    assert baseline.json()["settings"]["default_adapter"] == "auto"
    assert baseline.json()["settings"]["enabled"] is False
    res = client.patch(
        "/api/code_agent/settings",
        json={
            "level": "user",
            "patch": {"default_adapter": "codex"},
            "workspace": str(workspace),
            "expected_revision": baseline.json()["revision"],
        },
    )
    assert res.status_code == 200
    assert res.json()["settings"]["default_adapter"] == "codex"

    res2 = client.get("/api/code_agent/settings", params={"workspace": str(workspace)})
    assert res2.json()["settings"]["default_adapter"] == "codex"


def test_patch_project_settings_requires_workspace(client: TestClient) -> None:
    res = client.patch(
        "/api/code_agent/settings",
        json={"level": "project", "patch": {"default_adapter": "codex"}, "workspace": None},
    )
    assert res.status_code == 400


def test_reset_user_level_is_rejected(client: TestClient) -> None:
    res = client.post(
        "/api/code_agent/settings/reset",
        json={"level": "user", "workspace": None},
    )
    # pydantic Literal rejects this -> 422
    assert res.status_code in {400, 422}


@pytest.mark.parametrize(
    "patch", [{"level": "elsewhere", "patch": {}}, {"level": "user", "patch": "not-a-dict"}]
)
def test_invalid_patch_is_rejected_without_changing_settings(client, isolated_magi_home, patch):
    before = client.get("/api/code_agent/settings").json()
    response = client.patch(
        "/api/code_agent/settings", json={**patch, "expected_revision": before["revision"]}
    )
    assert response.status_code == 422
    assert client.get("/api/code_agent/settings").json() == before
    assert not list(isolated_magi_home.rglob("*.toml"))


# ---------------------------------------------------------------------------
# Delegation control endpoints
# ---------------------------------------------------------------------------

def _stage_delegation(workspace: Path, sid: str, did: str) -> Path:
    delegation_dir = workspace / ".magi" / "sessions" / sid / "delegations" / did
    delegation_dir.mkdir(parents=True, exist_ok=True)
    (delegation_dir / "result.json").write_text(
        '{"delegation_id": "%s", "success": true}' % did
    )
    (delegation_dir / "events.jsonl").write_text(
        '{"kind": "status", "ts_ms": 1, "payload": {}}\n'
        '{"kind": "assistant_text", "ts_ms": 2, "payload": {"text": "hi"}}\n'
    )
    return delegation_dir


def test_get_delegation_returns_result_and_events_tail(
    client: TestClient, tmp_path: Path,
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    delegation_id = "1" * 32
    delegation_dir = _stage_delegation(workspace, "s1", delegation_id)
    (delegation_dir / "changes.patch").write_text("--- a/x\n+++ b/x\n")
    res = client.get(
        f"/api/code_agent/delegations/s1/{delegation_id}",
        params={"workspace": str(workspace)},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["result"]["delegation_id"] == delegation_id
    assert len(body["events_tail"]) == 2
    assert "+++ b/x" in body["diff_text"]


def test_get_delegation_reports_corrupt_result_artifact(
    client: TestClient,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    delegation_id = "7" * 32
    delegation_dir = _stage_delegation(workspace, "s1", delegation_id)
    (delegation_dir / "result.json").write_text("not-json")

    res = client.get(
        f"/api/code_agent/delegations/s1/{delegation_id}",
        params={"workspace": str(workspace)},
    )

    assert res.status_code == 500
    assert "result artifact is invalid" in res.json()["detail"]


def test_get_delegation_reports_unreadable_patch_artifact(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    delegation_id = "8" * 32
    delegation_dir = _stage_delegation(workspace, "s1", delegation_id)
    patch_path = delegation_dir / "changes.patch"
    patch_path.write_text("--- a/x\n+++ b/x\n")
    original_read_text = Path.read_text

    def fail_patch_read(path: Path, *args, **kwargs) -> str:
        if path == patch_path:
            raise OSError("injected patch read failure")
        return original_read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", fail_patch_read)

    res = client.get(
        f"/api/code_agent/delegations/s1/{delegation_id}",
        params={"workspace": str(workspace)},
    )

    assert res.status_code == 500
    assert "patch artifact is unreadable" in res.json()["detail"]


def test_get_delegation_404_when_missing(client: TestClient, tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    res = client.get(
        f"/api/code_agent/delegations/s1/{'2' * 32}",
        params={"workspace": str(workspace)},
    )
    assert res.status_code == 404


def test_get_delegation_400_without_workspace(client: TestClient) -> None:
    res = client.get(f"/api/code_agent/delegations/s1/{'3' * 32}")
    assert res.status_code == 400


def test_post_cancel_unknown_delegation_returns_ok_false(
    client: TestClient, tmp_path: Path,
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    res = client.post(
        f"/api/code_agent/delegations/s1/{'a' * 32}/cancel",
        json={"workspace": str(workspace)},
    )
    assert res.status_code == 200
    assert res.json() == {"ok": False}


def test_post_apply_missing_delegation_returns_outcome_with_error(
    client: TestClient, tmp_path: Path,
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    res = client.post(
        f"/api/code_agent/delegations/s1/{'b' * 32}/apply",
        json={"workspace": str(workspace)},
    )
    assert res.status_code == 200
    outcome = res.json()["outcome"]
    assert outcome["applied"] is False
    assert "not found" in (outcome["error"] or "").lower()


def test_post_discard_when_missing_is_ok(client: TestClient, tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    res = client.post(
        f"/api/code_agent/delegations/s1/{'c' * 32}/discard",
        json={"workspace": str(workspace)},
    )
    assert res.status_code == 200
    assert res.json() == {"ok": True}


@pytest.mark.parametrize(
    ("session_id", "delegation_id"),
    [
        ("bad!session", "a" * 32),
        ("s1", "not-a-delegation"),
    ],
)
def test_delegation_endpoints_reject_unsafe_identity(
    client: TestClient,
    tmp_path: Path,
    session_id: str,
    delegation_id: str,
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()

    res = client.post(
        f"/api/code_agent/delegations/{session_id}/{delegation_id}/cancel",
        json={"workspace": str(workspace)},
    )

    assert res.status_code == 400


def test_get_delegation_rejects_symlinked_scope(
    client: TestClient,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    delegation_id = "4" * 32
    delegations_root = workspace / ".magi" / "sessions" / "s1" / "delegations"
    delegations_root.mkdir(parents=True)
    (delegations_root / delegation_id).symlink_to(
        outside,
        target_is_directory=True,
    )

    res = client.get(
        f"/api/code_agent/delegations/s1/{delegation_id}",
        params={"workspace": str(workspace)},
    )

    assert res.status_code == 400


def test_delegation_endpoint_rejects_symlink_workspace(
    client: TestClient,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    workspace_alias = tmp_path / "ws-alias"
    workspace_alias.symlink_to(workspace, target_is_directory=True)

    res = client.post(
        f"/api/code_agent/delegations/s1/{'5' * 32}/discard",
        json={"workspace": str(workspace_alias)},
    )

    assert res.status_code == 400


def test_get_delegation_rejects_symlinked_artifact_file(
    client: TestClient,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    delegation_id = "6" * 32
    delegation_dir = _stage_delegation(workspace, "s1", delegation_id)
    outside_result = tmp_path / "result.json"
    outside_result.write_text('{"private": true}')
    (delegation_dir / "result.json").unlink()
    (delegation_dir / "result.json").symlink_to(outside_result)

    res = client.get(
        f"/api/code_agent/delegations/s1/{delegation_id}",
        params={"workspace": str(workspace)},
    )

    assert res.status_code == 400


@pytest.mark.parametrize("level", ["user", "project"])
def test_invalid_patch_does_not_persist(client: TestClient, tmp_path: Path, level: str) -> None:
    request = {"level": level, "workspace": str(tmp_path / "workspace"), "patch": {"constraints": {"default_timeout_s": 120}}}
    request["expected_revision"] = client.get("/api/code_agent/settings", params={"workspace": request["workspace"]}).json()["revision"]
    saved = client.patch("/api/code_agent/settings", json=request)
    assert saved.status_code == 200
    request["expected_revision"] = saved.json()["revision"]
    request["patch"] = {"constraints": {"default_timeout_s": 0}}
    assert client.patch("/api/code_agent/settings", json=request).status_code == 422
    response = client.get("/api/code_agent/settings", params={"workspace": request["workspace"]})
    assert response.json()["settings"]["constraints"]["default_timeout_s"] == 120


def test_disabled_settings_discovery_does_not_execute_cli(client, monkeypatch):
    from magi.tools.code_agent import probe

    def unexpected(*args, **kwargs):
        pytest.fail("Passive discovery executed a process")

    monkeypatch.setattr(probe.subprocess, "run", unexpected)
    monkeypatch.setattr(probe, "_which_with_fallback", lambda _: Path("/local/fixture"))
    response = client.get("/api/code_agent/probe")
    assert response.status_code == 200
    assert response.json()["results"]["codex"]["installed"]
    assert probe.load_probe_cache(CodeAgentSettings()) is None


def test_project_cannot_write_through_a_settings_symlink(client, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / ".magi").symlink_to(tmp_path, target_is_directory=True)
    assert client.get("/api/code_agent/settings", params={"workspace": str(workspace)}).status_code == 422
    baseline = client.get("/api/code_agent/settings").json()
    response = client.patch("/api/code_agent/settings", json={
        "level": "project", "workspace": str(workspace),
        "patch": {"default_adapter": "auto"}, "expected_revision": baseline["revision"],
    })
    assert response.status_code == 422
    assert client.get("/api/code_agent/settings").json() == baseline


def test_probe_honors_saved_paths_and_never_substitutes_a_path_hit(client, isolated_magi_home, monkeypatch):
    import json
    import sys

    from magi.tools.code_agent import probe

    binary = Path(sys.executable).resolve()
    monkeypatch.setattr(probe, "_which_with_fallback", lambda name: binary)
    settings = isolated_magi_home / "code_agent.toml"
    probe.save_probe_cache({
        name: probe.ProbeResult(
            name=name, installed=True, binary_path="/cached", version="cached",
            detected_at=int(probe.time.time() * 1000), error=None,
        ) for name in ("claude_code", "codex")
    }, CodeAgentSettings())
    settings.write_text(f"[codex]\nbinary_path = {json.dumps(str(isolated_magi_home / 'gone'))}\n")
    response = client.get("/api/code_agent/probe")
    assert response.status_code == 200
    results = response.json()["results"]
    assert results["claude_code"]["binary_path"] == str(binary)
    assert not results["codex"]["installed"] and results["codex"]["binary_path"] is None
    settings.write_text(f"[codex]\nbinary_path = {json.dumps(str(binary))}\n")
    entry = client.get("/api/code_agent/probe").json()["results"]["codex"]
    assert entry["installed"] and entry["binary_path"] == str(binary)
    assert entry["version"] is None
