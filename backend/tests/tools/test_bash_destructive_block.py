"""bash tool must refuse destructive commands without a one-shot host approval."""

from __future__ import annotations

from _shared.capability_tools import dispatch_registered
import os
from pathlib import Path

import pytest

from magi.tools.builtin.bash_tool import BashTool
from magi_plugin_sdk.capability_tools import CapabilityContext
from magi.core.tool_context import ToolExecutionContext
from magi.tools.registry import ToolRegistry


requires_posix_bash = pytest.mark.skipif(
    os.name == "nt",
    reason="Bash is a host-native tool only on POSIX",
)


def _ctx(workspace: Path) -> CapabilityContext:
    return CapabilityContext(agent_id="a", workspace=str(workspace))


@pytest.mark.asyncio
async def test_destructive_blocked_without_confirm(tmp_path: Path) -> None:
    target = tmp_path / "victim"
    target.mkdir()
    (target / "f").write_text("x")
    res = await BashTool().execute({"command": f"rm -rf {target}"}, _ctx(tmp_path))
    assert not res.success
    assert (target / "f").exists(), "must not have run"
    assert res.data["risk_level"] == "destructive"
    assert "destructive" in (res.error or "").lower()
    assert "approval" in (res.error or "").lower()


@pytest.mark.asyncio
@requires_posix_bash
async def test_destructive_allowed_with_confirm(tmp_path: Path, monkeypatch) -> None:
    from magi.config import get_config

    monkeypatch.setattr(get_config().tools.bash, "enabled", True)
    registry = ToolRegistry()
    registry.register(BashTool)
    target = tmp_path / "victim"
    target.mkdir()
    (target / "f").write_text("x")
    args = {"command": f"rm -rf {target}"}
    ctx = ToolExecutionContext(agent_id="a", workspace=str(tmp_path), permissions=["dangerous_tools"])
    assert not (await dispatch_registered(registry, "bash", {**args, "confirm_destructive": True}, ctx)).success
    ctx.confirm_invocation("bash", args, target=object())
    assert not (await dispatch_registered(registry, "bash", args, ctx)).success
    ctx.confirm_invocation("bash", args, target=registry.get_tool("bash"))
    assert "confirm_destructive" not in {p.name for p in BashTool().schema.parameters}
    res = await dispatch_registered(registry, "bash", args, ctx)
    assert not (await dispatch_registered(registry, "bash", args, ctx)).success
    assert res.success, res.error
    assert not target.exists()
    assert res.data["risk_level"] == "destructive"


@pytest.mark.asyncio
@requires_posix_bash
async def test_read_only_includes_risk_level(tmp_path: Path) -> None:
    res = await BashTool().execute({"command": "echo hi"}, _ctx(tmp_path))
    assert res.success, res.error
    assert res.data["risk_level"] == "read_only"
    assert "hi" in res.data["stdout"]


@pytest.mark.asyncio
@requires_posix_bash
async def test_mutating_does_not_require_confirm(tmp_path: Path) -> None:
    res = await BashTool().execute({"command": f"echo hi > {tmp_path}/out.txt"}, _ctx(tmp_path))
    assert res.success, res.error
    assert res.data["risk_level"] == "mutating"

    assert (tmp_path / "out.txt").read_bytes() == b"hi\n"


@pytest.mark.asyncio
async def test_chained_destructive_command_never_runs_any_stage(tmp_path):
    import shlex

    victim = tmp_path / "foo"
    victim.mkdir()
    (victim / "content").write_bytes(b"keep this exact content")
    marker = tmp_path / "executed"
    command = f"cd {shlex.quote(str(tmp_path))} && echo started > executed && rm -rf foo"
    result = await BashTool().execute({"command": command}, _ctx(tmp_path))
    assert not result.success
    assert result.error_code == "POLICY_BLOCKED"
    assert result.data["risk_level"] == "destructive"
    assert not marker.exists()
    assert (victim / "content").read_bytes() == b"keep this exact content"


def test_approval_is_private_and_bound_to_exact_command_name_and_directory(tmp_path):
    ctx = ToolExecutionContext(agent_id="a", workspace=str(tmp_path))
    for name, command, cwd in [
        ("powershell", "first", str(tmp_path)), ("bash", "second", str(tmp_path)),
        ("bash", "first", str(tmp_path / "other")),
    ]:
        ctx.confirm_invocation("bash", {"command": "first", "cwd": str(tmp_path)})
        assert "first" not in ctx.model_dump_json()
        assert not ctx.consume_confirmation(name, {"command": command, "cwd": cwd})
        assert not ctx.consume_confirmation("bash", {"command": "first", "cwd": str(tmp_path)})
