"""Tests for CodeAgentService."""
from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any, Optional

import pytest

from magi.control.cancel import EventCancelToken
from magi.tools.code_agent.adapters.base import (
    AdapterRunOutcome,
    CancelToken,
    OnEvent,
)
from magi.tools.code_agent.settings import load_settings
from magi.tools.code_agent.contracts import (
    AdapterName,
    DelegateRequest,
    ProbeResult,
    RunEvent,
)
from magi.tools.code_agent.service import CodeAgentService


def _make_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "ci@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "CI"], cwd=path, check=True)
    (path / "src").mkdir()
    (path / "src" / "net.py").write_text("def connect():\n    return 1\n")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=path, check=True)
    return path


class _FakeAdapter:
    """A configurable fake that mutates the worktree and reports a fixed outcome."""

    def __init__(self, *, name: AdapterName, edit: Optional[tuple[str, str]] = None,
                 outcome_kwargs: Optional[dict[str, Any]] = None):
        self.name = name
        self.display_name = f"Fake {name}"
        self._edit = edit
        self._outcome_kwargs = outcome_kwargs or {}

    @classmethod
    async def detect(cls) -> ProbeResult:
        raise NotImplementedError

    async def run(
        self,
        req: DelegateRequest,
        *,
        cwd: Path,
        stdout_path: Path,
        stderr_path: Path,
        on_event: OnEvent,
        cancel_token: CancelToken,
        binary_path: str,
    ) -> AdapterRunOutcome:
        if self._edit is not None:
            rel, contents = self._edit
            target = cwd / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(contents)
        await asyncio.to_thread(stdout_path.parent.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(stdout_path.write_text, "fake adapter ran\n")
        await asyncio.to_thread(stderr_path.write_text, "")
        await on_event(RunEvent(kind="status", ts_ms=1, payload={"event": "fake"}))
        kwargs: dict[str, Any] = dict(
            exit_code=0, summary="fake summary", cost=None, error=None,
        )
        kwargs.update(self._outcome_kwargs)
        return AdapterRunOutcome(**kwargs)


class _NoopArtifactRegistry:
    async def register(self, **_kwargs) -> None:
        return None


async def _delegate(
    service: CodeAgentService,
    req: DelegateRequest,
    **kwargs: Any,
):
    return await service.delegate(
        req,
        artifact_registry=_NoopArtifactRegistry(),
        **kwargs,
    )


@pytest.fixture
def isolated_magi_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "magi_home"
    home.mkdir()
    monkeypatch.setenv("MAGI_HOME", str(home))
    (home / "code_agent.toml").write_text("enabled = true\n")
    return home


def _request(repo: Path, *, adapter: AdapterName = "claude_code") -> DelegateRequest:
    return DelegateRequest(
        delegation_id="c" * 32,
        session_id="s1",
        turn_id="turn-1",
        adapter=adapter,
        prompt="add max_retries to connect()",
        files_hint=["src/net.py"],
        workspace_root=str(repo),
        settings=load_settings(),
        timeout_s=30,
    )


@pytest.mark.asyncio
async def test_service_dry_run_succeeds_without_running_adapter(
    isolated_magi_home: Path,
    tmp_path: Path,
) -> None:
    repo = _make_repo(tmp_path / "repo")
    from unittest.mock import AsyncMock

    fake = _FakeAdapter(name="claude_code", edit=("src/net.py", "unexpected edit"))
    fake.run = AsyncMock(wraps=fake.run)
    service = CodeAgentService(
        adapters_factory=lambda: {"claude_code": fake},
        binary_paths={"claude_code": "/unused", "codex": "/unused"},
    )
    req = _request(repo)
    result = await _delegate(service, req, dry_run=True)
    assert result.success is True
    assert result.summary == "dry run"
    assert result.diff_stats.files_changed == 0
    delegation_dir = repo / ".magi" / "sessions" / "s1" / "delegations" / req.delegation_id
    assert (delegation_dir / "_bundle" / "TASK.md").is_file()

    fake.run.assert_not_awaited()
    assert (repo / "src/net.py").read_text() == "def connect():\n    return 1\n"
    assert not (delegation_dir / "stdout.log").exists()


@pytest.mark.asyncio
async def test_service_full_path_records_diff(
    isolated_magi_home: Path, tmp_path: Path,
) -> None:
    repo = _make_repo(tmp_path / "repo")
    fake = _FakeAdapter(
        name="claude_code",
        edit=("src/net.py", "def connect(max_retries=3):\n    return 1\n"),
    )
    service = CodeAgentService(
        adapters_factory=lambda: {"claude_code": fake},
        binary_paths={"claude_code": "/unused", "codex": "/unused"},
    )
    result = await _delegate(service, _request(repo))
    assert result.success is True, result.error
    assert result.diff_stats.files_changed == 1
    assert result.files_changed == ["src/net.py"]
    assert result.summary == "fake summary"
    delegation_dir = repo / ".magi" / "sessions" / "s1" / "delegations" / ("c" * 32)
    assert (delegation_dir / "changes.patch").is_file()
    diff_text = (delegation_dir / "changes.patch").read_text()
    assert "max_retries" in diff_text
    assert (delegation_dir / "result.json").is_file()


@pytest.mark.asyncio
async def test_service_auto_apply_returns_persists_and_broadcasts_final_result(
    isolated_magi_home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _make_repo(tmp_path / "repo")
    fake = _FakeAdapter(
        name="claude_code",
        edit=("src/net.py", "def connect(max_retries=3):\n    return 1\n"),
    )
    port = _FakeDelegationEventPort()
    service = CodeAgentService(
        adapters_factory=lambda: {"claude_code": fake},
        binary_paths={"claude_code": "/unused", "codex": "/unused"},
    )
    (isolated_magi_home / "code_agent.toml").write_text("enabled = true\nauto_apply = true\n")

    req = _request(repo)
    result = await _delegate(
        service,
        req,
        user_id="local_user",
        delegation_events=port,
    )

    assert result.success is True
    assert result.applied is True
    assert result.applied_at is not None
    assert result.applied_files == ["src/net.py"]
    assert "max_retries" in (repo / "src" / "net.py").read_text()
    result_path = (
        repo
        / ".magi"
        / "sessions"
        / req.session_id
        / "delegations"
        / req.delegation_id
        / "result.json"
    )
    assert json.loads(result_path.read_text()) == result.model_dump()
    assert port.state_summaries[-1] == ("finished", result.model_dump())


@pytest.mark.asyncio
async def test_service_removes_worktree_only_after_successful_adapter_execution(
    isolated_magi_home, tmp_path
):
    repo = _make_repo(tmp_path / "repo")
    observed_worktrees = []

    class InspectingAdapter(_FakeAdapter):
        async def run(self, request, **kwargs):
            cwd = kwargs["cwd"]
            assert cwd.is_dir()
            assert (cwd / "src/net.py").read_text() == "def connect():\n    return 1\n"
            observed_worktrees.append(cwd)
            return await super().run(request, **kwargs)

    fake = InspectingAdapter(name="claude_code", edit=("src/net.py", "updated content\n"))
    service = CodeAgentService(
        adapters_factory=lambda: {"claude_code": fake},
        binary_paths={"claude_code": "/unused"},
        cleanup_worktree=True,
    )
    req = _request(repo)
    result = await _delegate(service, req)
    assert result.success is True, result.error
    assert result.files_changed == ["src/net.py"]
    worktree = repo / ".magi/sessions/s1/worktrees" / req.delegation_id
    assert observed_worktrees == [worktree]
    assert not worktree.exists()
    registered = (await asyncio.to_thread(subprocess.run,
        ["git", "worktree", "list", "--porcelain"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )).stdout
    assert str(worktree) not in registered
    assert (repo / "src/net.py").read_text() == "def connect():\n    return 1\n"


class _FakeDelegationEventPort:
    """Fake DelegationEventPort that records calls for assertions."""

    def __init__(self):
        self.calls: list[tuple[str, str, str]] = []
        self.state_summaries: list[tuple[str, dict[str, Any]]] = []

    async def broadcast_event(
        self,
        *,
        user_id,
        session_id,
        turn_id,
        delegation_id,
        event,
    ):
        self.calls.append((delegation_id, turn_id, "event"))

    async def broadcast_state(
        self,
        *,
        user_id,
        session_id,
        turn_id,
        delegation_id,
        state,
        summary=None,
    ):
        self.calls.append((delegation_id, turn_id, state))
        self.state_summaries.append((state, dict(summary or {})))


class _RecordingArtifactRegistry:
    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.calls: list[dict[str, str]] = []

    async def register(
        self,
        *,
        session_id,
        turn_id,
        delegation_id,
        workspace_path,
    ):
        assert not (self.workspace / ".magi").exists()
        self.calls.append(
            {
                "session_id": session_id,
                "turn_id": turn_id,
                "delegation_id": delegation_id,
                "workspace_path": workspace_path,
            }
        )


@pytest.mark.asyncio
async def test_service_registers_artifact_before_first_workspace_write(
    isolated_magi_home: Path,
    tmp_path: Path,
) -> None:
    repo = _make_repo(tmp_path / "repo")
    registry = _RecordingArtifactRegistry(repo)
    service = CodeAgentService(
        adapters_factory=lambda: {"claude_code": _FakeAdapter(name="claude_code")},
        binary_paths={"claude_code": "/unused", "codex": "/unused"},
    )
    req = _request(repo)

    result = await service.delegate(
        req,
        dry_run=True,
        artifact_registry=registry,
    )

    assert result.success is True
    assert registry.calls == [
        {
            "session_id": "s1",
            "turn_id": "turn-1",
            "delegation_id": req.delegation_id,
            "workspace_path": str(repo),
        }
    ]
    assert (
        repo
        / ".magi"
        / "sessions"
        / req.session_id
        / "delegations"
        / req.delegation_id
        / "request.json"
    ).is_file()


@pytest.mark.asyncio
async def test_service_registration_failure_writes_no_artifact(
    isolated_magi_home: Path,
    tmp_path: Path,
) -> None:
    repo = _make_repo(tmp_path / "repo")

    class _FailingArtifactRegistry:
        async def register(self, **_kwargs):
            raise RuntimeError("registry unavailable")

    service = CodeAgentService(
        adapters_factory=lambda: {"claude_code": _FakeAdapter(name="claude_code")},
        binary_paths={"claude_code": "/unused", "codex": "/unused"},
    )

    with pytest.raises(RuntimeError, match="registry unavailable"):
        await service.delegate(
            _request(repo),
            dry_run=True,
            artifact_registry=_FailingArtifactRegistry(),
        )
    assert not (repo / ".magi").exists()


@pytest.mark.asyncio
async def test_service_missing_registry_writes_no_artifact(
    isolated_magi_home: Path,
    tmp_path: Path,
) -> None:
    repo = _make_repo(tmp_path / "repo")
    service = CodeAgentService(
        adapters_factory=lambda: {"claude_code": _FakeAdapter(name="claude_code")},
        binary_paths={"claude_code": "/unused", "codex": "/unused"},
    )

    with pytest.raises(RuntimeError, match="artifact registry is required"):
        await service.delegate(
            _request(repo),
            artifact_registry=None,
            dry_run=True,
        )
    assert not (repo / ".magi").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("dry_run", [False, True])
async def test_service_checks_git_before_registering_artifact(
    isolated_magi_home: Path,
    tmp_path: Path,
    dry_run: bool,
) -> None:
    workspace = tmp_path / "plain"
    workspace.mkdir()
    calls: list[dict[str, Any]] = []

    class _ArtifactRegistry:
        async def register(self, **kwargs):
            calls.append(kwargs)

    service = CodeAgentService(
        adapters_factory=lambda: {"claude_code": _FakeAdapter(name="claude_code")},
        binary_paths={"claude_code": "/unused", "codex": "/unused"},
    )
    req = _request(workspace)

    result = await service.delegate(
        req,
        dry_run=dry_run,
        artifact_registry=_ArtifactRegistry(),
    )

    assert result.success is False
    assert "git repository" in (result.error or "").lower()
    assert calls == []
    assert not (workspace / ".magi").exists()


@pytest.mark.asyncio
async def test_service_rejects_symlink_workspace_before_writing(
    isolated_magi_home: Path,
    tmp_path: Path,
) -> None:
    repo = _make_repo(tmp_path / "repo")
    alias = tmp_path / "repo-alias"
    alias.symlink_to(repo, target_is_directory=True)
    req = _request(repo).model_copy(update={"workspace_root": str(alias)})
    service = CodeAgentService(
        adapters_factory=lambda: {"claude_code": _FakeAdapter(name="claude_code")},
        binary_paths={"claude_code": "/unused", "codex": "/unused"},
    )

    with pytest.raises(ValueError):
        await _delegate(service, req, dry_run=True)
    assert not (repo / ".magi").exists()


@pytest.mark.asyncio
async def test_service_rejects_symlinked_artifact_scope_without_writing_target(
    isolated_magi_home: Path,
    tmp_path: Path,
) -> None:
    repo = _make_repo(tmp_path / "repo")
    outside = tmp_path / "outside"
    outside.mkdir()
    (repo / ".magi").symlink_to(outside, target_is_directory=True)
    service = CodeAgentService(
        adapters_factory=lambda: {"claude_code": _FakeAdapter(name="claude_code")},
        binary_paths={"claude_code": "/unused", "codex": "/unused"},
    )

    with pytest.raises(ValueError):
        await _delegate(service, _request(repo), dry_run=True)
    assert list(outside.iterdir()) == []


@pytest.mark.asyncio
async def test_service_broadcasts_state_when_user_id_present(
    isolated_magi_home: Path, tmp_path: Path,
) -> None:
    """When user_id is supplied, the service must broadcast started + finished."""
    repo = _make_repo(tmp_path / "repo")

    port = _FakeDelegationEventPort()
    service = CodeAgentService(
        adapters_factory=lambda: {"claude_code": _FakeAdapter(name="claude_code")},
        binary_paths={"claude_code": "/unused", "codex": "/unused"},
    )
    req = _request(repo)
    await _delegate(
        service,
        req,
        user_id="local_user",
        delegation_events=port,
    )

    states = [call[2] for call in port.calls if call[2] != "event"]
    assert states[0] == "started"
    assert states[-1] == "finished"
    assert {call[1] for call in port.calls} == {"turn-1"}


@pytest.mark.asyncio
async def test_service_broadcasts_failed_on_unknown_adapter(
    isolated_magi_home: Path,
    tmp_path: Path,
) -> None:
    repo = _make_repo(tmp_path / "repo")

    port = _FakeDelegationEventPort()
    service = CodeAgentService(
        adapters_factory=lambda: {"claude_code": _FakeAdapter(name="claude_code")},
        binary_paths={"claude_code": "/unused", "codex": "/unused"},
    )
    req = DelegateRequest(
        delegation_id="f" * 32,
        session_id="s1",
        turn_id="turn-1",
        adapter="codex",
        prompt="x",
        files_hint=[],
        workspace_root=str(repo),
        settings=load_settings(),
        timeout_s=30,
    )
    result = await _delegate(
        service,
        req,
        user_id="local_user",
        delegation_events=port,
    )
    states = [call[2] for call in port.calls if call[2] != "event"]
    assert states == ["started", "failed"]
    assert result.success is False
    assert result.error == "adapter not configured: codex"
    assert port.state_summaries[-1] == ("failed", result.model_dump())
    result_path = repo / ".magi/sessions/s1/delegations" / req.delegation_id / "result.json"
    assert json.loads(result_path.read_text()) == result.model_dump()


@pytest.mark.asyncio
async def test_service_does_not_broadcast_when_user_id_missing(
    isolated_magi_home: Path, tmp_path: Path,
) -> None:
    repo = _make_repo(tmp_path / "repo")

    port = _FakeDelegationEventPort()
    service = CodeAgentService(
        adapters_factory=lambda: {"claude_code": _FakeAdapter(name="claude_code")},
        binary_paths={"claude_code": "/unused", "codex": "/unused"},
    )
    await _delegate(
        service,
        _request(repo),
        delegation_events=port,
    )  # no user_id
    assert port.calls == []


@pytest.mark.asyncio
async def test_service_cancel_signals_active_delegation(
    isolated_magi_home: Path,
    tmp_path: Path,
) -> None:
    """A running delegation should expose its cancel token via the registry."""
    repo = _make_repo(tmp_path / "repo")
    seen_cancelled: list[bool] = []
    started = asyncio.Event()

    class _SlowAdapter:
        name = "claude_code"
        display_name = "Slow"

        @classmethod
        async def detect(cls):
            raise NotImplementedError

        async def run(
            self,
            req,
            *,
            cwd,
            stdout_path,
            stderr_path,
            on_event,
            cancel_token,
            binary_path
        ):
            stdout_path.parent.mkdir(parents=True, exist_ok=True)
            stdout_path.write_text("")
            stderr_path.write_text("")
            started.set()
            await cancel_token.wait()
            seen_cancelled.append(cancel_token.cancelled)
            return AdapterRunOutcome(
                exit_code=-1, summary=None, cost=None, error="cancelled by user", cancelled=True
            )

    service = CodeAgentService(
        adapters_factory=lambda: {"claude_code": _SlowAdapter()},
        binary_paths={"claude_code": "/unused", "codex": "/unused"},
    )
    req = _request(repo)
    assert CodeAgentService.cancel(req.delegation_id) is False
    delegate_task = asyncio.create_task(_delegate(service, req))
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        assert CodeAgentService.cancel(req.delegation_id) is True
        result = await asyncio.wait_for(delegate_task, timeout=2)
    finally:
        if not delegate_task.done():
            delegate_task.cancel()
        await asyncio.gather(delegate_task, return_exceptions=True)
    assert seen_cancelled == [True]
    assert result.success is False
    assert result.cancelled is True
    assert req.delegation_id not in CodeAgentService._ACTIVE_CANCEL_TOKENS

    assert CodeAgentService.cancel(req.delegation_id) is False


@pytest.mark.asyncio
async def test_service_bridges_runtime_cancellation_and_broadcasts_cancelled(
    isolated_magi_home: Path,
    tmp_path: Path,
) -> None:
    repo = _make_repo(tmp_path / "repo")
    adapter_started = asyncio.Event()

    class _WaitingAdapter:
        name = "claude_code"
        display_name = "Waiting"

        @classmethod
        async def detect(cls):
            raise NotImplementedError

        async def run(
            self,
            req,
            *,
            cwd,
            stdout_path,
            stderr_path,
            on_event,
            cancel_token,
            binary_path,
        ):
            stdout_path.write_text("")
            stderr_path.write_text("")
            adapter_started.set()
            await cancel_token.wait()
            return AdapterRunOutcome(
                exit_code=-1,
                summary=None,
                cost=None,
                error=f"adapter cancelled: {cancel_token.reason}",
                cancelled=True,
            )

    port = _FakeDelegationEventPort()
    cancellation = EventCancelToken()
    service = CodeAgentService(
        adapters_factory=lambda: {"claude_code": _WaitingAdapter()},
        binary_paths={"claude_code": "/unused", "codex": "/unused"},
    )
    task = asyncio.create_task(
        _delegate(
            service,
            _request(repo),
            user_id="local_user",
            delegation_events=port,
            cancellation=cancellation,
        )
    )
    await asyncio.wait_for(adapter_started.wait(), timeout=2)
    cancellation.cancel("background_task_cancelled")
    result = await asyncio.wait_for(task, timeout=2)

    assert result.cancelled is True
    assert "background_task_cancelled" in (result.error or "")
    assert port.state_summaries[-1] == ("cancelled", result.model_dump())


@pytest.mark.asyncio
async def test_cancellation_signal_survives_waiter_release_and_cross_thread_cancel():
    from magi.tools.code_agent.adapters.base import CancelToken

    token = CancelToken()
    abandoned = asyncio.create_task(token.wait())
    active = asyncio.create_task(token.wait())
    await asyncio.sleep(0)
    abandoned.cancel()
    with pytest.raises(asyncio.CancelledError):
        await abandoned
    assert not token.cancelled
    await asyncio.to_thread(token.cancel, "shutdown")
    await asyncio.wait_for(active, timeout=1)
    token.cancel("second")
    assert token.reason == "shutdown"


@pytest.mark.asyncio
async def test_disabled_delegate_cannot_create_work_or_call_adapter(isolated_magi_home, tmp_path):
    from unittest.mock import AsyncMock

    repo = _make_repo(tmp_path / "repo")
    (isolated_magi_home / "code_agent.toml").write_text("enabled = false")
    artifacts = AsyncMock()
    result = await CodeAgentService().delegate(_request(repo), artifact_registry=artifacts)
    assert not result.success and "disabled" in result.error
    assert not (repo / ".magi").exists()
    artifacts.register.assert_not_awaited()


@pytest.mark.asyncio
async def test_revocation_during_admission_stops_before_worktree(isolated_magi_home, tmp_path):
    from unittest.mock import Mock

    class Registry:
        async def register(self, **_kwargs):
            (isolated_magi_home / "code_agent.toml").write_text("enabled = false")

    service = CodeAgentService()
    service._create_worktree_or_failure = Mock()
    result = await service.delegate(_request(_make_repo(tmp_path / "repo")), artifact_registry=Registry())
    assert not result.success and "disabled" in result.error
    service._create_worktree_or_failure.assert_not_called()



@pytest.mark.asyncio
async def test_policy_change_while_registering_stops_before_worktree(isolated_magi_home, tmp_path):
    from unittest.mock import Mock

    class Registry:
        async def register(self, **_kwargs):
            (isolated_magi_home / "code_agent.toml").write_text('enabled = true\n[codex]\nsandbox = "read-only"')

    service = CodeAgentService()
    service._create_worktree_or_failure = Mock()
    result = await service.delegate(_request(_make_repo(tmp_path / "repo"), adapter="codex"), artifact_registry=Registry())
    assert not result.success and "settings changed" in result.error
    service._create_worktree_or_failure.assert_not_called()


@pytest.mark.asyncio
async def test_read_only_delegation_never_publishes_a_patch(isolated_magi_home, tmp_path):
    (isolated_magi_home / "code_agent.toml").write_text(
        'enabled = true\nauto_apply = true\n[codex]\nsandbox = "read-only"'
    )
    repo = _make_repo(tmp_path / "repo")
    fake = _FakeAdapter(name="codex", edit=("src/net.py", "wrong"))
    result = await _delegate(
        CodeAgentService(adapters_factory=lambda: {"codex": fake}, binary_paths={"codex": "/unused"}),
        _request(repo, adapter="codex"),
    )
    assert not result.success and not result.applied and "Read-only" in result.error
    assert not result.files_changed and not await asyncio.to_thread(Path(result.diff_path).read_text)
    assert (repo / "src/net.py").read_text() == "def connect():\n    return 1\n"
