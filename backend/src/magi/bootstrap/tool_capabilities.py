"""Composition-root assembly of tool capability ports.

Lives in bootstrap/ (outside the numbered layer stack) because it wires
adapters over services from many layers — that is composition, not domain
logic. Each adapter stays thin and delegates lifecycle-heavy behavior back to
the owning layer.
"""
from __future__ import annotations

from typing import Any

from magi.core.tool_capabilities import AskOutcome, PrivateToolCaller, ToolCapabilities

_capabilities: ToolCapabilities | None = None


def _private_caller(owner: str) -> PrivateToolCaller:
    from magi.memory.use_context import current_use

    use = current_use()
    if not use or use.purpose != "chat" or not use.permits_private(owner):
        raise ValueError("A live private owner conversation is required")
    use.evidence.protect_private_read()
    return PrivateToolCaller(
        user_id=owner,
        may_read_watch_evidence=not use.chat_only and use.records is None,
        offered_sources=use.offered_sources,
        protect=use.evidence.protect_private_read,
    )


class _HostTracePort:
    def get_trace_snapshot(self, *, user_id, session_id, turn_id):
        from magi.api.services import get_chat_trace_read_service
        return get_chat_trace_read_service().get_trace_snapshot(
            user_id=user_id, session_id=session_id, turn_id=turn_id
        )

    def get_turn_activity_map(self, *, user_id, session_id):
        from magi.api.services import get_chat_trace_read_service
        return get_chat_trace_read_service().get_turn_activity_map(
            user_id=user_id, session_id=session_id
        )


class _HostDelegationEventPort:
    async def broadcast_event(
        self,
        *,
        user_id,
        session_id,
        turn_id,
        delegation_id,
        event,
    ):
        from magi.transport.code_agent_events import broadcast_delegation_event
        await broadcast_delegation_event(
            user_id=user_id,
            session_id=session_id,
            turn_id=turn_id,
            delegation_id=delegation_id,
            event=event,
        )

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
        from magi.transport.code_agent_events import broadcast_delegation_state
        await broadcast_delegation_state(
            user_id=user_id,
            session_id=session_id,
            turn_id=turn_id,
            delegation_id=delegation_id,
            state=state,
            summary=summary or {},
        )


class _HostDelegationArtifactPort:
    _registry = None

    def _get_registry(self):
        if self._registry is None:
            from magi.chat.code_delegation_artifacts import (
                ChatCodeDelegationArtifactRegistry,
            )

            from magi.chat.provider import get_chat_store
            self._registry = ChatCodeDelegationArtifactRegistry(repository=get_chat_store())
        return self._registry

    async def register(
        self,
        *,
        session_id,
        turn_id,
        delegation_id,
        workspace_path,
    ):
        await self._get_registry().register(
            session_id=session_id,
            turn_id=turn_id,
            delegation_id=delegation_id,
            workspace_path=workspace_path,
        )


class _HostBackgroundPort:
    async def suspend_waiting_user(self, task_id: str, *, request_id: str, reason: str = "awaiting_user_answer") -> bool:
        from magi.agent.background.provider import resolve_background_task_manager
        return await resolve_background_task_manager().suspend_waiting_user(
            task_id, request_id=request_id, reason=reason
        )

    async def resume_from_wait(self, task_id: str, *, request_id: str) -> bool:
        from magi.agent.background.provider import resolve_background_task_manager
        return await resolve_background_task_manager().resume_from_wait(task_id, request_id=request_id)


class _HostTaskQueryPort:
    async def query(self, **kwargs: Any) -> dict[str, Any]:
        from magi.agent.background.provider import resolve_background_task_manager
        from magi.agent.background.query import BackgroundTaskQueryService

        return await BackgroundTaskQueryService(resolve_background_task_manager().store).query(**kwargs)


class _HostEnvironmentPort:
    async def read_client(self, *, user_id: str, session_id: str, turn_id: str) -> dict[str, Any]:
        from magi.chat.client_environment import read_client_environment
        from magi.chat.provider import get_chat_store

        if not user_id or not session_id or not turn_id:
            return {"status": "unknown", "subject": "interaction_client"}
        try:
            store = get_chat_store()
        except RuntimeError:
            return {"status": "unavailable", "subject": "interaction_client"}
        return await read_client_environment(store, user_id=user_id, session_id=session_id, turn_id=turn_id)

    async def read_location(self) -> dict[str, Any]:
        from magi.location.provider import get_location_sample_store
        from magi.location.snapshot import read_host_location

        try:
            store = get_location_sample_store()
        except RuntimeError:
            return {"status": "unavailable", "subject": "service_host", "user_location": "unknown"}
        return await read_host_location(store)


class _HostPersonalRetrievalPort:
    async def retrieve(self, request, *, source_scope, retrieval_policy, context):
        from magi.memory.use_context import model_lookup

        async with model_lookup(request.user_id):
            return await self._retrieve(request, source_scope=source_scope, retrieval_policy=retrieval_policy, context=context)

    async def _retrieve(self, request, *, source_scope, retrieval_policy, context):
        from magi.awareness.retrieval.service import PersonalRetrievalService
        from magi.core.container import get_container
        from magi.identity import CANONICAL_LOCAL_USER
        from magi.memory.provider import get_hybrid_retrieval_service, get_unified_memory
        from magi.memory.source_read_governance import SourceReadGovernance
        from magi.plugins.provider import resolve_plugin_manager, resolve_source_registry, resolve_plugin_projection_service

        principal = context.invocation.principal_id if context.invocation else context.env_vars.get("user_id")
        if principal != str(CANONICAL_LOCAL_USER) or request.user_id != principal:
            raise PermissionError("Personal retrieval requires the current local user")
        manager = resolve_plugin_manager()
        state = get_container().runtime_bootstrap_context()
        service = PersonalRetrievalService(
            memory=get_hybrid_retrieval_service(), registry=resolve_source_registry(),
            store=state.plugins.source_store, get_connection=manager.connection_store.get,
            governance=SourceReadGovernance(get_unified_memory()),
            projection=resolve_plugin_projection_service(),
        )
        return await service.retrieve(request, source_scope=source_scope,
            retrieval_policy=retrieval_policy, cancellation=context.cancellation)


class _HostMemoryQueryPort:
    """Adapter that routes MemoryQueryPort calls to the host memory layer.

    All imports are lazy (inside methods) so this adapter never causes
    a top-level import of host memory internals from bootstrap.
    """

    _service = None

    def build_query(self, **kwargs):
        from magi.memory.hybrid_retrieval import build_query
        return build_query(**kwargs)

    def _get_service(self):
        """Return (and lazily initialise) the shared HybridRetrievalService."""
        if self._service is None:
            from magi.memory.provider import get_hybrid_retrieval_service
            self._service = get_hybrid_retrieval_service()
        return self._service

    async def query(self, request):
        from magi.memory.use_context import model_lookup

        async with model_lookup(request.user_id):
            return await self._get_service().query(request)

    async def get_canonical_names(self, entity_ids):
        from magi.memory.l2.entities.catalog.lookup import get_canonical_names
        from magi.memory.use_context import current_use, model_lookup

        parent = current_use()
        async with model_lookup(parent.owner_id if parent else None) as use:
            if not use.allows_external or use.records:
                return {}
            return await get_canonical_names(self._get_service().memory_db_path, entity_ids)

    def project_historical_recall(
        self,
        *,
        payload,
        request,
        canonical_names=None,
    ):
        from magi.memory.retrieval_projection import project_historical_recall
        return project_historical_recall(
            payload=payload,
            request=request,
            canonical_names=canonical_names,
        )

    def make_conversation_turn(self, **kwargs):
        from magi.memory.hybrid_retrieval.models import ConversationTurn
        return ConversationTurn(**kwargs)

    async def get_tool_advisory(self, *, tool_names: list[str]) -> list[dict[str, Any]]:
        """Read advisory data while keeping memory persistence host-owned."""
        try:
            from magi.memory.provider import get_unified_memory
            unified_memory = get_unified_memory()
        except Exception:
            return []
        store = unified_memory.l4
        if store is None:
            return []
        return await store.get_tool_advisory(tool_names=tool_names)


class _HostChatPort:
    """Adapter routing ChatPort calls to host chat layer (lazy imports)."""

    _ingestion_service = None

    def _get_ingestion(self):
        if self._ingestion_service is None:
            from magi.chat.attachment_ingestion import LocalChatAttachmentIngestionService
            self._ingestion_service = LocalChatAttachmentIngestionService()
        return self._ingestion_service

    async def list_attachments(
        self, *, user_id: str, session_id: str, before: str | None,
    ) -> dict[str, Any]:
        from magi.chat.provider import get_chat_read_service

        page = await get_chat_read_service().aget_session_attachment_page(
            user_id, session_id, limit=20, before=before,
        )
        return {"references": page.references, "next_before": page.before}

    def get_attachment_payload(self, user_id, session_id, attachment_id):
        from magi.chat.provider import get_chat_read_service
        return get_chat_read_service().get_attachment_payload(user_id, session_id, attachment_id)

    async def prepare_runtime_attachment(self, *, session_id, turn_id, attachment):
        from magi.core.chat_assets.mutations import run_chat_asset_mutation

        return await run_chat_asset_mutation(
            self._get_ingestion().prepare_runtime_attachment,
            session_id=session_id,
            turn_id=turn_id,
            attachment=attachment,
        )

    async def ingest_local_file(self, *, session_id, turn_id, file_path, original_name=None, mime_type=None):
        from magi.core.chat_assets.mutations import run_chat_asset_mutation

        return await run_chat_asset_mutation(
            self._get_ingestion().ingest_local_file,
            session_id=session_id,
            turn_id=turn_id,
            file_path=file_path,
            original_name=original_name,
            mime_type=mime_type,
        )

    async def manage_stickers(
        self, *, user_id: str, session_id: str, action: str,
        attachment_id: str | None = None, name: str | None = None,
        sticker_id: str | None = None,
    ) -> dict[str, Any]:
        import asyncio
        from magi.chat.provider import get_chat_read_service
        from magi.chat.stickers import ChatStickerLibrary
        from magi.core.chat_assets.mutations import run_chat_asset_mutation

        library = ChatStickerLibrary()
        if action == "list":
            return {"stickers": await asyncio.to_thread(library.catalog, user_id)}
        if action == "save":
            if not attachment_id or not name:
                raise ValueError("Saving a sticker requires an attachment ID and name.")
            attachment = await get_chat_read_service().aget_attachment_payload(
                user_id, session_id, attachment_id,
            )
            if attachment is None:
                raise ValueError("Image attachment is not available in the current session.")
            sticker = await run_chat_asset_mutation(
                library.save, user_id=user_id, session_id=session_id, attachment=attachment, name=name,
            )
        elif action == "remove":
            if not sticker_id:
                raise ValueError("Removing a sticker requires its library ID.")
            sticker = await run_chat_asset_mutation(library.remove, user_id=user_id, sticker_id=sticker_id)
        else:
            raise ValueError("Invalid sticker action.")
        return {"action": action, "sticker": sticker}


class _HostImageGenPort:
    """Adapter routing ImageGenPort calls to host llm layer (lazy imports)."""

    def create_adapter(self, *, provider_id, provider_settings, model, registry, timeout, proxy_url=None):
        from magi.llm.image_generation.factory import create_image_generation_adapter
        return create_image_generation_adapter(
            provider_id=provider_id,
            provider_settings=provider_settings,
            model=model,
            registry=registry,
            timeout=timeout,
            proxy_url=proxy_url,
        )

    async def publish_usage_span(self, **kwargs):
        from magi.runtime_trace.usage_tracing import publish_llm_usage_span
        await publish_llm_usage_span(**kwargs)


class _HostDetachPort:
    """Adapter routing DetachPort calls to the host run-control layer (lazy imports)."""

    def _signal(self):
        from magi.control.run_control import current_detach_signal
        return current_detach_signal()

    def is_available(self) -> bool:
        return self._signal() is not None

    def is_requested(self) -> bool:
        s = self._signal()
        return bool(s and s.is_requested())

    def request(self, *, reason: str, requested_by: str = "llm", note: str = "") -> None:
        from magi.control.run_control import DetachRequested
        s = self._signal()
        if s is not None:
            s.request(DetachRequested(reason=reason, requested_by=requested_by, note=note))


class _HostInteractionPort:
    """Adapter implementing the SDK ask-user capability over the control plane."""

    async def ask(
        self,
        *,
        session_id: str,
        user_id: str | None,
        turn_id: str | None,
        question: str,
        options: list[str],
        allow_free_text: bool,
        timeout_seconds: float | None,
        background: bool = False,
        background_task_id: str | None = None,
        background_port: Any = None,
        cancellation: Any = None,
    ) -> AskOutcome:
        from magi.control.ask_service import ControlAskRequest, ControlAskService

        outcome = await ControlAskService.from_runtime().ask(
            ControlAskRequest(
                session_id=session_id,
                user_id=user_id,
                turn_id=turn_id,
                question=question,
                options=options,
                allow_free_text=allow_free_text,
                timeout_seconds=timeout_seconds,
                background=background,
                background_task_id=background_task_id,
                background_port=background_port,
                cancellation=cancellation,
            )
        )
        return AskOutcome(
            answered=outcome.answered,
            answer=outcome.answer,
            resolution=outcome.resolution,
            timed_out=outcome.timed_out,
        )


def build_tool_capabilities() -> ToolCapabilities:
    """Return the process-wide tool-capabilities bundle (built once)."""
    global _capabilities
    if _capabilities is None:
        _capabilities = ToolCapabilities(
            trace=_HostTracePort(),
            delegation_events=_HostDelegationEventPort(),
            delegation_artifacts=_HostDelegationArtifactPort(),
            background=_HostBackgroundPort(),
            memory_query=_HostMemoryQueryPort(),
            private_caller=_private_caller,
            personal_retrieval=_HostPersonalRetrievalPort(),
            chat=_HostChatPort(),
            image_gen=_HostImageGenPort(),
            interaction=_HostInteractionPort(),
            detach=_HostDetachPort(),
            task_query=_HostTaskQueryPort(),
            environment=_HostEnvironmentPort(),
        )
    return _capabilities


def reset_tool_capabilities() -> None:
    """Drop the cached bundle so the next build re-assembles it (tests only)."""
    global _capabilities
    _capabilities = None
