"""Bind restricted child materials to one interactive decision and a live audience."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from ..execution.child_context import ChildLaunchContext
from magi.core.tool_scope import scoped_tools
from magi.llm.model_context import ResolvedModel, unknown_model_context

from .worker_launch_options import LaunchGroup, LaunchWorker, ManageWorkers


class HandoffHost(Protocol):
    _active_model_provider: Callable[[], ResolvedModel] | None
    _llm_adapter: Any

    def _resolve_tools_for_preset(self, preset: str) -> list[str]: ...


@dataclass(frozen=True, slots=True)
class Disclosure:
    audience: tuple[str, str]
    arguments: dict[str, Any]


def _has_prior_dialogue(context: ChildLaunchContext) -> bool:
    if not context.parent_dialogue:
        return False
    try:
        dialogue: object = json.loads(context.parent_dialogue)
    except ValueError:
        return True
    return dialogue != [{"role": "user", "content": context.env_vars.get("current_user_text")}]


def _audience(host: HandoffHost) -> tuple[str, str]:
    selected = host._active_model_provider
    profile = selected().context if selected else unknown_model_context(host._llm_adapter)
    audience = profile.provider_id, profile.model_id
    if any(not key or key == "unknown" for key in audience):
        raise PermissionError("A known receiving model is required for this handoff")
    return audience


def disclosure(
    host: HandoffHost, request: LaunchWorker | LaunchGroup | ManageWorkers, context: ChildLaunchContext,
) -> Disclosure | None:
    """Compute the material at the host boundary, including group defaults."""
    if isinstance(request, ManageWorkers):
        return None
    protected = (
        context.before_dispatch is not None or not context.allow_memory_lookup
        or context.restricted_material or _has_prior_dialogue(context)
    )
    if not protected:
        return None
    if not context.caller_user_id or not context.caller_session_id:
        raise PermissionError("Restricted handoffs require an authenticated user and session")
    assignments = request.assignments() if isinstance(request, LaunchGroup) else [request]
    include_dialogue = any(item.inherit_context for item in assignments)
    if include_dialogue and not context.allow_memory_lookup:
        raise PermissionError("A restricted run cannot transfer the parent conversation")
    audience = _audience(host)
    tools = tuple(tuple(scoped_tools(
        f"child_{item.preset.value}", host._resolve_tools_for_preset(item.preset.value),
        memory=context.allow_memory_lookup,
    )) for item in assignments)
    # Pass a separate display object to the permission system. It must never
    # be reparsed as tool arguments or persisted as an additional task field.
    transfer = {
        "provider": audience[0], "model": audience[1],
        "parent_run": context.env_vars.get("run_id"), "revision": context.env_vars.get("run_revision"),
        "parent_instruction": context.instruction_version,
        "memory_access": context.allow_memory_lookup,
        "dialogue": context.parent_dialogue if include_dialogue else "",
        "assignments": [
            {**item.model_dump(mode="json"), "tools": list(scope)}
            for item, scope in zip(assignments, tools, strict=True)
        ],
    }
    return Disclosure(audience, {
        "action": "launch", "run_in_background": request.run_in_background,
        "parallel": request.parallel if isinstance(request, LaunchGroup) else False,
        "handoff": transfer,
    })


async def authorize_handoff(
    host: HandoffHost, request: LaunchWorker | LaunchGroup, context: ChildLaunchContext,
) -> ChildLaunchContext:
    """Consume the exact transfer once, before any worker or queue entry exists."""
    expected = disclosure(host, request, context)
    if expected is None:
        return context
    if not context.consume_confirmation("agent", expected.arguments, target=host):
        raise PermissionError("A fresh approval of the child material is required. Continue in the parent run.")

    async def verify() -> None:
        if context.before_dispatch is not None:
            await context.before_dispatch()
        if disclosure(host, request, context) != expected:
            raise PermissionError("Child material, receiving model or capability scope changed")

    await verify()
    scoped: ChildLaunchContext = context.model_copy(update={"before_dispatch": verify, "model_audience": expected.audience})
    return scoped
