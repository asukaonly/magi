"""Public host services admitted only under a live, original tool invocation.

The worker sends a method and strict JSON request. Services and principal,
session, turn, cancellation and background authority remain in the host.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from magi_plugin_sdk.capabilities import (
    AskUserRequest,
    AskUserResult,
    HOST_METHODS,
    HostMethod,
    MemoryFinding,
    MemorySearchRequest,
    MemorySearchResult,
)
from magi_plugin_sdk.capability_tools import AskOutcome
from magi_plugin_sdk.host_services import MAX_HOST_SERVICE_BYTES, validate_host_payload
from magi_plugin_sdk.runtime import InvocationIdentity, OperationSpec, PluginConnection
from magi_plugin_sdk.tools import ToolExecutionContext as PublicToolExecutionContext

from ..control.tool_interaction import ask, ask_allowed
from ..core.tool_capabilities import ControlAskRequest, MemoryQueryPort
from ..core.tool_context import ToolExecutionContext
from ..core.tool_scope import run_allows_tool
from ..identity import CANONICAL_LOCAL_USER
from .process_broker import CapabilityDenied


@runtime_checkable
class HostServiceAuthorizer(Protocol):
    def authorize_host_service(
        self,
        identity: InvocationIdentity,
        connection: PluginConnection,
        spec: OperationSpec,
        parameters: dict[str, Any],
        method: HostMethod,
    ) -> bool: ...


def public_context(context: PublicToolExecutionContext) -> PublicToolExecutionContext:
    """Project an exact SDK value; never serialize a host subtype or live handles."""
    return PublicToolExecutionContext(
        agent_id=context.agent_id,
        invocation=context.invocation,
        connection=context.connection,
        task_id=context.task_id,
        workspace=context.workspace,
        permissions=list(context.permissions),
        enabled_features=list(context.enabled_features),
    )


@dataclass(frozen=True, slots=True)
class _HostGrant:
    """One authorized callback on the original host port and connection."""

    context: ToolExecutionContext
    method: HostMethod
    identity: InvocationIdentity
    connection: PluginConnection
    turn_id: str
    authorize: Callable[[HostMethod], bool]
    memory: MemoryQueryPort | None = None
    interaction: Callable[[ControlAskRequest], Awaitable[AskOutcome]] | None = None

    async def recheck(self) -> None:
        context = self.context
        if await context.is_cancelled():
            raise CapabilityDenied("Host service invocation was cancelled")
        if context.before_dispatch is not None:
            try:
                await context.before_dispatch()
            except (PermissionError, RuntimeError) as exc:
                raise CapabilityDenied("Host service authority was revoked") from exc
        current = _grant(context, self.method)
        if (
            current is None or current.identity != self.identity or current.connection != self.connection
            or current.turn_id != self.turn_id or current.memory is not self.memory
            or current.interaction is not self.interaction
            or current.authorize is not self.authorize
        ):
            raise CapabilityDenied("Host service authority was revoked")


def _grant(context: PublicToolExecutionContext, method: str) -> _HostGrant | None:
    if not isinstance(context, ToolExecutionContext):
        return None
    identity, connection = context.invocation, context.connection
    turn = context.env_vars.get("turn_id")
    ports, authorize = context.capabilities, context.host_service_authorize
    if (
        identity is None or connection is None or not connection.enabled
        or identity.plugin_id != connection.plugin_id or identity.connection_id != connection.connection_id
        or identity.principal_id != str(CANONICAL_LOCAL_USER)
        or context.env_vars.get("user_id") != identity.principal_id or not identity.session_id
        or context.env_vars.get("session_id") != identity.session_id or not turn
        or ports is None or authorize is None or method not in context.host_service_grants
    ):
        return None
    if method == "memory.search":
        if ports.memory_query is None or not run_allows_tool(
            context.execution_preset, "memory_query", memory=context.allow_memory_lookup,
        ) or authorize("memory.search") is not True:
            return None
        return _HostGrant(
            context, "memory.search", identity, connection.model_copy(deep=True), turn, authorize,
            memory=ports.memory_query,
        )
    if method == "interaction.ask" and ports.interaction is not None and ask_allowed(context):
        if authorize("interaction.ask") is True:
            return _HostGrant(
                context, "interaction.ask", identity, connection.model_copy(deep=True), turn, authorize,
                interaction=ports.interaction,
            )
    return None


def permitted_host_methods(context: PublicToolExecutionContext) -> tuple[HostMethod, ...]:
    """Discovery and execution use the same grants. Discovery confers no authority."""
    return tuple(method for method in HOST_METHODS if _grant(context, method) is not None)


async def dispatch_host_service(
    context: PublicToolExecutionContext,
    method: str,
    request: object,
) -> dict[str, Any]:
    """Dispatch an allowlisted request. Callbacks cannot supply authority fields."""
    grant = _grant(context, method)
    if grant is None:
        raise CapabilityDenied("Host method was not granted to this invocation")
    validate_host_payload(request)
    await grant.recheck()
    result: MemorySearchResult | AskUserResult
    if grant.memory is not None:
        query = MemorySearchRequest.model_validate(request)
        result = await asyncio.wait_for(
            _memory_search(grant, grant.memory, query), timeout=30.0,
        )
    else:
        question = AskUserRequest.model_validate(request)
        result = await asyncio.wait_for(
            _ask_user(grant.context, question), timeout=question.timeout_seconds + 1.0
        )
    await grant.recheck()
    response = result.model_dump(mode="json")
    validate_host_payload(response)
    return response


async def _memory_search(
    grant: _HostGrant, port: MemoryQueryPort, request: MemorySearchRequest,
) -> MemorySearchResult:
    context = grant.context
    query = port.build_query(
        query=request.query,
        user_id=grant.identity.principal_id,
        session_id=grant.identity.session_id,
        limit=request.limit,
        exclude_user_text=context.env_vars.get("current_user_text"),
        context_signals={
            "workspace_path": context.env_vars.get("memory_context_workspace"),
            "user_text": context.env_vars.get("current_user_text") or request.query,
            "task_category": context.env_vars.get("intent", ""),
        },
    )
    payload = await port.query(query)
    entity_ids: set[str] = set()
    for records, keys in (
        (payload.l2_relationships, ("subject_id", "object_id")),
        (payload.l2_assertions, ("entity_id", "target_entity_id")),
        (payload.l2_entity_cards, ("entity_id",)),
    ):
        for record in records:
            for key in keys:
                value = record.get(key)
                if isinstance(value, str) and value:
                    entity_ids.add(value)
    names = {}
    if entity_ids:
        await grant.recheck()
        names = await port.get_canonical_names(entity_ids)
    recall = port.project_historical_recall(payload=payload, request=query, canonical_names=names)
    findings: list[MemoryFinding] = []
    truncated = len(recall.findings) > request.limit or len(recall.summary) > 2000
    for raw in recall.findings[: request.limit]:
        statement = raw["statement"]
        evidence = raw.get("evidence_text")
        clipped = len(statement) > 2000 or (evidence is not None and len(evidence) > 2000)
        findings.append(
            MemoryFinding.model_validate(
                {
                    "statement": statement[:2000],
                    "source_layer": raw["source_layer"],
                    "kind": raw["kind"],
                    "occurred_at": raw.get("occurred_at"),
                    "status": raw.get("status"),
                    "evidence_semantics": raw.get("evidence_semantics"),
                    "correction_status": raw.get("correction_status"),
                    "evidence_text": evidence[:2000] if evidence is not None else None,
                    "truncated": clipped,
                }
            )
        )
        truncated = truncated or clipped
    result = MemorySearchResult.model_validate(
        {
            "status": recall.status,
            "summary": recall.summary[:2000],
            "findings": [item.model_dump(mode="json") for item in findings],
            "insufficient_evidence": recall.insufficient_evidence,
            "truncated": truncated,
        }
    )
    # The byte budget also covers multibyte text and JSON escape expansion.
    while (
        len(json.dumps(result.model_dump(mode="json"), ensure_ascii=False).encode("utf-8"))
        > MAX_HOST_SERVICE_BYTES
    ):
        result = result.model_copy(update={"findings": result.findings[:-1], "truncated": True})
    return result


async def _ask_user(context: ToolExecutionContext, request: AskUserRequest) -> AskUserResult:
    outcome = await ask(
        context,
        question=request.question,
        options=list(request.options),
        allow_free_text=request.allow_free_text,
        timeout_seconds=request.timeout_seconds,
    )
    return AskUserResult.model_validate(outcome, from_attributes=True)


__all__ = [
    "HostServiceAuthorizer",
    "public_context",
    "permitted_host_methods",
    "dispatch_host_service",
]
