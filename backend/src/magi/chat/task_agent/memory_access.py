"""Bind personal memory to the root speaker and the exact recipients of one chat run."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from hashlib import sha256
import json
from typing import TYPE_CHECKING

from magi.agent.run_triggers import MAGI_NATIVE_SOURCES
from magi.agent.task_agents.common import UserMessagePayload
from magi.agent.task_agents.handlers.contracts import ChatRuntimeContext
from magi.core.memory_lookup_policy import restricts_to_chat
from magi.core.record_selection import RecordAccess, SourceResolver
from magi.delivery.routing import build_delivery_plan
from magi.memory.use_context import ChatReceipt, OWNER_PRIVATE, UseContext, bind_use

from .delivery_dispatch import ChatDeliveryDispatchPort
from .record_lookup import asks_personal_fact, explicit_record_query, refuses_read, requires_prior_statement


if TYPE_CHECKING:
    from .coordinator import ChatExecutionCoordinator


@asynccontextmanager
async def run_memory_scope(
    context: ChatRuntimeContext, coordinator: ChatExecutionCoordinator | None,
) -> AsyncIterator[None]:
    """Deny inherited access for actor recovery contexts without an authenticated owner."""
    if coordinator is not None and getattr(context, "user_id", None):
        use = await coordinator.memory_use(context)
    else:
        use = UseContext.capture(
            owner_id="", sender_ref="", persona_id=None, purpose="chat", visibility_scope="restricted",
        )
    with bind_use(use):
        yield


async def turn_memory_use(
    context: ChatRuntimeContext, dispatcher: ChatDeliveryDispatchPort | None,
    *, chat_receipt: ChatReceipt | None = None, resolve_source: SourceResolver | None = None,
) -> UseContext:
    """Resolve inherited destinations once. Unverified recipients get no private recall."""
    owner = context.user_id
    persona = context.active_persona_id
    payload = context.latest_payload if isinstance(context.latest_payload, UserMessagePayload) else None
    trigger = getattr(context.active_run, "trigger", None)
    ingress = getattr(trigger, "ingress", None)
    denied = UseContext.capture(
        owner_id=owner, sender_ref="", persona_id=persona, purpose="chat",
        visibility_scope="restricted", audience="unverified",
    )
    if not owner or not context.session_id:
        return denied
    if payload and (payload.user_id != owner or payload.session_id != context.session_id
                   or payload.ingress != ingress):
        return denied
    if payload and payload.delivery_targets and not trigger:
        return denied
    if trigger and trigger.requester != owner:
        return denied
    if payload:
        external = payload.source not in MAGI_NATIVE_SOURCES
    elif trigger and trigger.trigger_type in {"user_message", "external_inbound"}:
        external = trigger.trigger_type == "external_inbound"
    else:
        return denied
    origin = ingress.origin if external and ingress else None
    if external:
        if (not ingress or ingress.origin.registry_key == "chat_sse" or ingress.reply_to != ingress.origin
                or (payload and payload.source != ingress.origin.registry_key)):
            return denied
    elif ingress and (ingress.origin.registry_key != "chat_sse" or ingress.origin.target_id != context.session_id
                      or ingress.reply_to != ingress.origin):
        return denied

    native = build_delivery_plan(session_id=context.session_id, user_id=owner)
    if dispatcher is None:
        if external or (payload and payload.delivery_targets) or (trigger and trigger.payload.get("delivery_targets")):
            return denied
        plan = native
    else:
        try:
            plan = await dispatcher.resolve_delivery_plan(context)
        except (OSError, RuntimeError, TypeError, ValueError):
            return denied
    if (plan.session_id != context.session_id or plan.user_id != owner
            or not plan.targets or plan.targets[0] != native.targets[0]
            or (external and origin not in plan.targets)):
        return denied

    source = payload.source if payload else None
    message = payload.content if payload else None
    if payload and refuses_read(payload):
        return denied
    selection = payload.record_selection if payload else None
    chat_only = restricts_to_chat(message or "") or bool(payload and not selection and requires_prior_statement(payload))
    if selection and (
        not payload or external or payload.source != "api" or plan != native or not payload.turn_id
        or payload.content != context.latest_user_message
    ):
        return denied
    resolver = None if chat_only else resolve_source
    records = await asyncio.to_thread(RecordAccess.resolve, selection, resolver) if selection else None
    turn_id = payload.turn_id if payload else None
    destinations = tuple(payload.delivery_targets or ()) if payload else ()

    async def resolve_bindings() -> tuple[str, ...] | None:
        if plan == native:
            return ()
        if dispatcher is None:
            return None
        return await dispatcher.private_target_bindings(plan, origin=origin)

    bindings = await resolve_bindings()
    if bindings is None or len(bindings) != len(plan.targets) - 1:
        return denied
    origin_ref = bindings[plan.targets[1:].index(origin)] if origin is not None else None

    async def verify() -> bool:
        return bool(
            context.user_id == owner and context.session_id == plan.session_id
            and context.active_persona_id == persona
            and (dispatcher is None or (context.owner_recall_delivery_plan == plan
                                        and context.origin_owner_ref == origin_ref))
            and getattr(context.active_run, "trigger", None) == trigger
            and (not payload or (context.latest_payload is payload and payload.user_id == owner
                                 and payload.session_id == plan.session_id and payload.ingress == ingress
                                 and payload.source == source and payload.turn_id == turn_id and payload.content == message
                                 and tuple(payload.delivery_targets or ()) == destinations))
            and (not payload or payload.record_selection == selection)
            and (not records or await asyncio.to_thread(RecordAccess.resolve, records.selection, resolver) == records)
            and await resolve_bindings() == bindings
        )

    # The postprocessor commits the very same plan, including inherited defaults.
    if dispatcher is not None:
        context.owner_recall_delivery_plan = plan
        context.origin_owner_ref = origin_ref
    recipients = [target.to_dict() for target in plan.targets[1:]]
    audience = sha256(json.dumps([recipients, bindings], sort_keys=True).encode()).hexdigest() if recipients else "local"
    return UseContext.capture(
        owner_id=owner, sender_ref=owner, persona_id=persona, purpose="chat",
        visibility_scope=OWNER_PRIVATE, audience=audience,
        explicit_lookup=bool(payload and payload.content == context.latest_user_message and (
            records or explicit_record_query(payload) or asks_personal_fact(payload)
        )),
        chat_only=chat_only, records=records,
        verify_delivery=verify, chat_receipt=chat_receipt,
    )
