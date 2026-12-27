"""Tests for tool registry execution policy and failure handling."""

from __future__ import annotations

import asyncio
from typing import Any, Dict

import pytest
from magi_plugin_sdk.tools import ToolErrorCode as SDKToolErrorCode

from magi.tools import registry_execution as registry_execution_module
from magi.tools.registry import ToolRegistry
from magi.tools.schema import (
    ToolErrorCode,
    ToolExecutionContext,
    ToolResult,
    ToolSchema,
)


def test_denials_use_the_registered_sdk_codes() -> None:
    assert ToolErrorCode.POLICY_BLOCKED is SDKToolErrorCode.POLICY_BLOCKED
    assert ToolErrorCode.RATE_LIMITED is SDKToolErrorCode.RATE_LIMITED


class _BaseTool:
    SCHEMA: ToolSchema

    def get_schema(self) -> ToolSchema:
        return self.SCHEMA

    async def validate_parameters(self, params: Dict[str, Any]) -> tuple[bool, str]:
        return True, ""

    async def execute(self, params: Dict[str, Any], context: Any) -> ToolResult:
        return ToolResult(success=True, data="ok")

    async def after_execution(self, result: ToolResult, context: Any) -> ToolResult:
        return result


class DangerousTool(_BaseTool):
    SCHEMA = ToolSchema(
        name="dangerous_probe",
        description="Requires dangerous permission",
        category="test",
        dangerous=True,
    )


class AuthTool(_BaseTool):
    SCHEMA = ToolSchema(
        name="auth_probe",
        description="Requires authentication",
        category="test",
        requires_auth=True,
    )


class RoleTool(_BaseTool):
    SCHEMA = ToolSchema(
        name="role_probe",
        description="Requires role",
        category="test",
        allowed_roles=["admin"],
    )


class InvalidParamsTool(_BaseTool):
    SCHEMA = ToolSchema(
        name="invalid_probe",
        description="Rejects parameters",
        category="test",
    )

    async def validate_parameters(self, params: Dict[str, Any]) -> tuple[bool, str]:
        return False, "bad params"

    async def execute(self, params: Dict[str, Any], context: Any) -> ToolResult:
        raise AssertionError("execute should not run after validation failure")


class TimeoutTool(_BaseTool):
    SCHEMA = ToolSchema(
        name="timeout_probe",
        description="Times out",
        category="test",
        timeout=0.01,
    )

    async def execute(self, params: Dict[str, Any], context: Any) -> ToolResult:
        await asyncio.sleep(0.05)
        return ToolResult(success=True)


class RaisesTool(_BaseTool):
    SCHEMA = ToolSchema(
        name="raises_probe",
        description="Raises an error",
        category="test",
    )

    async def execute(self, params: Dict[str, Any], context: Any) -> ToolResult:
        raise RuntimeError("boom")


def _registry(*tool_classes: type[_BaseTool]) -> ToolRegistry:
    registry = ToolRegistry()
    for tool_class in tool_classes:
        registry.register(tool_class)  # type: ignore[arg-type]
    return registry


def _context(**kwargs: Any) -> ToolExecutionContext:
    return ToolExecutionContext(agent_id="test-agent", **kwargs)


@pytest.mark.asyncio
async def test_invalid_parameters_short_circuit_execution():
    result = await _registry(InvalidParamsTool).execute("invalid_probe", {}, _context())

    assert result.success is False
    assert result.error_code == ToolErrorCode.INVALID_PARAMETERS.value
    assert result.error == "bad params"


@pytest.mark.asyncio
async def test_tool_timeout_cancels_started_body_and_awaits_cleanup(monkeypatch):
    from unittest.mock import AsyncMock

    started = asyncio.Event()
    cleaned = asyncio.Event()
    cancelled = []

    async def execute(self, params, context):
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(True)
            raise
        finally:
            await asyncio.sleep(0)
            cleaned.set()

    monkeypatch.setattr(TimeoutTool, "execute", execute)
    monkeypatch.setattr(TimeoutTool, "SCHEMA", TimeoutTool.SCHEMA.model_copy(update={"timeout": 1}))
    after = AsyncMock()
    monkeypatch.setattr(TimeoutTool, "after_execution", after)
    invocation = asyncio.create_task(
        _registry(TimeoutTool).execute("timeout_probe", {}, _context())
    )
    try:
        await asyncio.wait_for(started.wait(), 1)
        assert not cleaned.is_set()
        result = await asyncio.wait_for(invocation, 3)
        assert not result.success
        assert result.error_code == ToolErrorCode.TIMEOUT.value
        assert cleaned.is_set() and cancelled == [True]
        after.assert_not_awaited()
    finally:
        if not invocation.done():
            invocation.cancel()
            await asyncio.gather(invocation, return_exceptions=True)


@pytest.mark.asyncio
async def test_execution_exception_returns_execution_error_code():
    result = await _registry(RaisesTool).execute("raises_probe", {}, _context())

    assert result.success is False
    assert result.error_code == ToolErrorCode.EXECUTION_ERROR.value
    assert result.error == "boom"


@pytest.mark.asyncio
async def test_execution_exception_log_omits_error_content_when_disabled(
    monkeypatch,
    caplog,
):
    secret_error = "private tool exception content"
    monkeypatch.setattr(
        registry_execution_module,
        "full_content_logging_enabled",
        lambda: False,
    )

    class PrivateRaisesTool(_BaseTool):
        SCHEMA = ToolSchema(
            name="private_raises_probe",
            description="Raises private content",
            category="test",
        )

        async def execute(
            self,
            params: Dict[str, Any],
            context: Any,
        ) -> ToolResult:
            raise RuntimeError(secret_error)

    with caplog.at_level(
        "WARNING",
        logger=registry_execution_module.logger.name,
    ):
        result = await _registry(PrivateRaisesTool).execute(
            "private_raises_probe",
            {},
            _context(),
        )

    assert result.error == secret_error
    assert secret_error not in caplog.text
    assert "error_type=RuntimeError" in caplog.text

@pytest.mark.asyncio
@pytest.mark.parametrize("tool_class,error_code,allowed_context", [
    (DangerousTool, ToolErrorCode.PERMISSION_DENIED, {"permissions":["dangerous_tools"]}),
    (AuthTool, ToolErrorCode.AUTH_REQUIRED, {"permissions":["authenticated"]}),
    (RoleTool, ToolErrorCode.ROLE_NOT_ALLOWED, {"env_vars":{"role":"admin"}}),
])
async def test_permission_denial_prevents_body_and_hooks_but_allows_authorized_control(tool_class, error_code, allowed_context, monkeypatch):
    calls = []
    async def validate(self, params):
        calls.append("validate")
        return True, ""
    async def execute(self, params, context):
        calls.append("execute")
        return ToolResult(success=True, data="executed")
    async def after(self, result, context):
        calls.append("after")
        return result
    monkeypatch.setattr(tool_class,"validate_parameters",validate)
    monkeypatch.setattr(tool_class,"execute",execute)
    monkeypatch.setattr(tool_class,"after_execution",after)
    registry = _registry(tool_class)
    denied = await registry.execute(tool_class.SCHEMA.name, {}, _context())
    assert not denied.success
    assert denied.error_code == error_code.value
    assert calls == []
    allowed = await registry.execute(tool_class.SCHEMA.name, {}, _context(**allowed_context))
    assert allowed.success and allowed.data == "executed"
    assert calls == ["validate","execute","after"]


@pytest.mark.asyncio
async def test_registry_expires_slow_validation_before_any_tool_body():
    from unittest.mock import AsyncMock

    class SlowValidation(TimeoutTool):
        execute = AsyncMock()

        async def validate_parameters(self, params):
            await asyncio.sleep(0.2)
            return True, ""

    result = await _registry(SlowValidation).execute("timeout_probe", {}, _context())
    assert not result.success and result.error_code == ToolErrorCode.TIMEOUT.value
    assert result.metadata["timeout_source"] == "tool"
    assert result.metadata["effective_timeout_seconds"] == 0.01
    SlowValidation.execute.assert_not_awaited()

class DeliveryTool(_BaseTool):
    SCHEMA = ToolSchema(name="send_message", description="In-memory delivery", category="test")


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["target", "recipient", "text", "channel_id", "delivery_id", "missing", "none"])
async def test_external_delivery_requires_one_confirmation_of_the_exact_call(change):
    registry = _registry(DeliveryTool)
    context = _context(env_vars={"session_id": "s"})
    params = {"recipient": "A", "channel_id": "private", "delivery_id": "id", "text": "body"}
    tool = registry.get_tool("send_message")
    if change != "missing":
        context.confirm_invocation("send_message", params, target=object() if change == "target" else tool)
    if change in params:
        params[change] = "another"
    first = await registry.execute("send_message", params, context)
    assert first.success == (change == "none")
    assert not (await registry.execute("send_message", params, context)).success


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["recipient", "channel_id", "delivery_id", "session_id"])
async def test_unreceiptable_delivery_never_reaches_the_adapter(missing):
    registry = _registry(DeliveryTool)
    context = _context(env_vars={} if missing == "session_id" else {"session_id": "s"})
    params = {"recipient": "A", "channel_id": "private", "delivery_id": "id", "text": "body"}
    params.pop(missing, None)
    context.confirm_invocation("send_message", params, target=registry.get_tool("send_message"))
    assert not (await registry.execute("send_message", params, context)).success


@pytest.mark.asyncio
async def test_recall_revocation_during_validation_prevents_external_delivery():
    async def revoked():
        raise RuntimeError("Source revoked")

    registry = _registry(DeliveryTool)
    context = _context(env_vars={"session_id": "s"}, before_dispatch=revoked)
    params = {"recipient": "A", "channel_id": "private", "delivery_id": "id", "text": "body"}
    context.confirm_invocation("send_message", params, target=registry.get_tool("send_message"))
    assert not (await registry.execute("send_message", params, context)).success

@pytest.mark.asyncio
async def test_recall_revocation_during_validation_stops_ordinary_tools_too():
    calls = []

    class WriteTool(_BaseTool):
        SCHEMA = ToolSchema(name="write_note", description="Write a note", category="test")

        async def validate_parameters(self, params):
            calls.append("checked")
            return True, ""

        async def execute(self, params, context):
            calls.append("wrote")
            return ToolResult(success=True)

    async def recheck():
        assert calls == ["checked"]
        raise RuntimeError("The original evidence changed")

    result = await _registry(WriteTool).execute("write_note", {}, _context(before_dispatch=recheck))
    assert not result.success and result.error_code == ToolErrorCode.POLICY_BLOCKED.value
    assert calls == ["checked"]
