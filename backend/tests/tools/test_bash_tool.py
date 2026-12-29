from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from magi_plugin_sdk.subprocess import BoundedStreamOutput, BoundedSubprocessResult
from magi.tools.builtin.bash_tool import (
    BashTool,
    _build_subprocess_env,
    _decode_bounded_stream,
    _decode_process_output_with_encoding,
)
from magi_plugin_sdk.capability_tools import CapabilityContext
from magi.tools.shell_context import shell_proxy


@pytest.mark.parametrize("shell_name", ["bash", "powershell"])
def test_nonzero_exit_is_a_completed_command_observation(shell_name: str) -> None:
    from magi.agent.execution.tool_invocation_service import _effect_state_from_result
    from magi.agent.execution.tool_effects import ToolEffectState
    from magi.tools.builtin.bash_tool import _decode_bounded_process_output
    from magi.tools.builtin.powershell_tool import PowerShellTool

    stream = BoundedStreamOutput(tail=b"test failed", total_bytes=11, truncated=False, spill_path=None)
    output = _decode_bounded_process_output(BoundedSubprocessResult(
        returncode=1, stdout=stream, stderr=stream, timed_out=False,
    ))
    request = SimpleNamespace(command="run-tests", timeout=30)
    if shell_name == "bash":
        result = BashTool()._result_from_output(request, output, {})
    else:
        result = PowerShellTool()._result_from_output(
            executable="powershell", request=request, output=output, risk_data={},
        )
    assert result.success and result.error_code is None
    assert result.data["return_code"] == 1
    assert result.data["command_succeeded"] is False
    assert _effect_state_from_result(result) is ToolEffectState.SUCCEEDED


@pytest.mark.parametrize(
    "case_expected_text,case_encoding",
    [
        pytest.param("path: Z:\\测试目录", "utf-8", id="decode_process_output_prefers_utf8"),
        pytest.param(
            "'ls' 不是内部或外部命令",
            "cp936",
            id="decode_process_output_falls_back_to_windows_code_page",
        ),
    ],
)
def test_process_output_decoding_handles_supported_encodings(
    monkeypatch, case_expected_text, case_encoding
):
    monkeypatch.setattr(
        "magi.tools.builtin.bash_tool._candidate_output_encodings", lambda: ["utf-8", "cp936"]
    )
    text = case_expected_text
    decoded, _ = _decode_process_output_with_encoding(text.encode(case_encoding))
    assert decoded == text


@pytest.mark.asyncio
async def test_bash_missing_executable_returns_unsupported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "magi.tools.builtin.bash_tool._resolve_bash_executable",
        lambda: None,
    )

    result = await BashTool().execute(
        {"command": "echo hi"},
        CapabilityContext(agent_id="test-agent", workspace="."),
    )

    assert result.success is False
    assert result.error_code == "UNSUPPORTED"
    assert result.error == "Bash executable not found on PATH"


def test_decode_with_encoding_reports_winning_codec(monkeypatch):
    monkeypatch.setattr(
        "magi.tools.builtin.bash_tool._candidate_output_encodings",
        lambda: ["utf-8", "cp936"],
    )

    text = "'ls' 不是内部或外部命令"
    decoded, encoding = _decode_process_output_with_encoding(text.encode("cp936"))

    assert decoded == text
    assert encoding == "cp936"


def test_decode_with_encoding_falls_back_with_replacement(monkeypatch):
    monkeypatch.setattr(
        "magi.tools.builtin.bash_tool._candidate_output_encodings",
        lambda: ["ascii"],
    )

    decoded, encoding = _decode_process_output_with_encoding(b"\xff\xfe")

    assert encoding == "utf-8/replace"
    assert "\ufffd" in decoded


def test_build_subprocess_env_sets_utf8_hints(monkeypatch):
    monkeypatch.delenv("PYTHONIOENCODING", raising=False)
    monkeypatch.delenv("PYTHONUTF8", raising=False)
    monkeypatch.delenv("LC_ALL", raising=False)
    monkeypatch.delenv("LANG", raising=False)

    env = _build_subprocess_env(shell_proxy())

    assert env["PYTHONIOENCODING"] == "utf-8"
    assert env["PYTHONUTF8"] == "1"

    if os.name != "nt":
        assert env["LC_ALL"] == "C.UTF-8"
        assert env["LANG"] == "C.UTF-8"


def test_build_subprocess_env_respects_existing_locale(monkeypatch):
    monkeypatch.setenv("LANG", "ja_JP.eucJP")
    monkeypatch.delenv("LC_ALL", raising=False)
    monkeypatch.delenv("PYTHONIOENCODING", raising=False)

    env = _build_subprocess_env(shell_proxy())

    if os.name != "nt":
        # Should not clobber an explicit non-UTF-8 locale set by the operator.
        assert env["LANG"] == "ja_JP.eucJP"
        assert "LC_ALL" not in env
    assert env["PYTHONIOENCODING"] == "utf-8"


def test_build_subprocess_env_removes_proxy_when_disabled(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://env-proxy:7890")
    monkeypatch.setattr(
        "magi.config.get_config",
        lambda: SimpleNamespace(network=SimpleNamespace(proxy_url=lambda: None)),
    )

    env = _build_subprocess_env(shell_proxy())

    assert "HTTP_PROXY" not in env
    assert "http_proxy" not in env


def test_build_subprocess_env_uses_configured_proxy(monkeypatch):
    monkeypatch.setattr(
        "magi.config.get_config",
        lambda: SimpleNamespace(network=SimpleNamespace(proxy_url=lambda: "http://127.0.0.1:7890")),
    )

    env = _build_subprocess_env(shell_proxy())

    assert env["HTTP_PROXY"] == "http://127.0.0.1:7890"
    assert env["HTTPS_PROXY"] == "http://127.0.0.1:7890"


def test_decode_truncated_utf8_tail_uses_replacement() -> None:
    encoded = "前后".encode("utf-8")
    stream = BoundedStreamOutput(
        tail=encoded[1:],
        total_bytes=len(encoded) + 10,
        truncated=True,
        spill_path=None,
    )

    decoded, encoding = _decode_bounded_stream(stream)

    assert decoded.endswith("后")
    assert "\ufffd" in decoded
    assert encoding == "utf-8/replace"


@pytest.mark.asyncio
async def test_bash_timeout_keeps_partial_output_and_bounded_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[object, dict[str, object]]] = []
    spill_path = Path("C:/temp/full-stdout.bin")

    async def fake_run(command: object, **kwargs: object) -> BoundedSubprocessResult:
        calls.append((command, kwargs))
        return BoundedSubprocessResult(
            returncode=1,
            stdout=BoundedStreamOutput(
                tail="部分输出".encode("utf-8"),
                total_bytes=100_000,
                truncated=True,
                spill_path=spill_path,
            ),
            stderr=BoundedStreamOutput(
                tail=b"",
                total_bytes=0,
                truncated=False,
                spill_path=None,
            ),
            timed_out=True,
        )

    monkeypatch.setattr("magi.tools.builtin.bash_tool.run_bounded_subprocess", fake_run)
    monkeypatch.setattr(
        "magi.tools.builtin.bash_tool._resolve_bash_executable",
        lambda: "/usr/bin/bash",
    )
    tool = BashTool()
    maximum = next(
        parameter.max_value for parameter in tool.schema.parameters if parameter.name == "timeout"
    )
    assert maximum is None
    assert (await tool.validate_parameters({"command": "echo hi", "timeout": 3600}))[0]
    result = await tool.execute(
        {"command": "echo hi", "cwd": ".", "timeout": 30},
        CapabilityContext(agent_id="test-agent", workspace="."),
    )

    assert result.success is False
    assert result.error_code == "TIMEOUT"
    assert result.data["command"] == "echo hi"
    assert result.data["stdout"] == "部分输出"
    assert result.data["return_code"] == 1
    assert result.data["stdout_total_bytes"] == 100_000
    assert result.data["stdout_truncated"] is True
    assert result.data["stdout_spill_path"] == str(spill_path)
    assert result.data["timed_out"] is True
    command, kwargs = calls[0]
    assert command == ["/usr/bin/bash", "-c", "echo hi"]
    assert kwargs["shell"] is False
    assert kwargs["timeout"] is None
    assert kwargs["max_spill_bytes"] == 0


def test_shell_environment_excludes_parent_secrets_and_proxy_credentials(monkeypatch):
    monkeypatch.setattr(
        "magi.config.get_config",
        lambda: SimpleNamespace(network=SimpleNamespace(proxy_url=lambda: "http://name:password@proxy:8080")),
    )
    private = ["MAGI_HOME", "SERVICE_TOKEN", "UNRELATED_CUSTOM_VALUE", "BASH_ENV", "PYTHONPATH", "HTTP_PROXY"]
    for name in private:
        monkeypatch.setenv(name, "parent-only")
    env = _build_subprocess_env(shell_proxy())
    assert set(private).isdisjoint(env)
    assert not any("password" in value for value in env.values())
