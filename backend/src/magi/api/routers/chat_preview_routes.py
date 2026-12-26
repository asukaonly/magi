"""HTTP API for /chat/preview — returns timed persona preview bubbles.

Production wiring concerns are deliberately deferred until the dependency
callables fire on first request:
- ``persona_loader_dep`` resolves a ``(seed_slug, locale)`` pair to a complete
  persona config. The production implementation reads the bundled preset
  file at ``personalities/{locale}/{seed_slug}.json`` — the same source the
  onboarding seed-previews list comes from — and raises :class:`ValueError` when
  the seed is unknown so the router can return HTTP 400.
- ``llm_call_dep`` returns a callable that streams text chunks. The production
  implementation adapts the configured ``core`` scenario's
  :meth:`LLMAdapter.chat_stream` into the
  ``(*, system_prompt, messages, model) -> AsyncIterator[str]`` shape.
- ``core_model_dep`` returns the ``core`` scenario's currently-selected model
  id from the live config.
- ``relationship_dep`` only resolves for explicit saved-persona trials.

Tests inject their own callables for isolation.
"""

from __future__ import annotations

from collections.abc import Awaitable
from contextlib import nullcontext
from functools import partial
import time
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable, Optional

from fastapi import APIRouter, HTTPException

from magi.api.routers.chat_preview_schemas import (
    PreviewDeliverySegment,
    PreviewMessageRequest,
    PreviewMessageResponse,
    TrialReceipt,
)
from magi.agent.response_rhythm import (
    SEGMENT_SENTINEL,
    ResponseRhythmPlanner,
    split_on_sentinel,
    strip_segmentation_sentinel,
)
from magi.chat_preview import (
    PreviewMessage,
    PreviewMode,
    build_preview_prompt_package,
    run_preview,
)
from magi.chat_preview.comparison import TrialInputs
from magi.chat_preview.relationship import (
    TrialExpired, TrialRelationship, TrialRuntime, TrialSource, TrialUnavailable,
)
from magi.config import get_config
from magi.core.chat_expression import parse_chat_expression
from magi.core.logger import get_logger
from magi.llm.streaming_events import stream_scope
from magi.utils.diagnostic_logging import usage_only_diagnostics
from magi.personality.authoring import require_persona_minimum
from magi.personality.communication import ConversationLanguage
from magi.personality.loader import PersonalityConfig
from magi.api.services.config_secrets import (
    llm_settings_have_masked_secrets,
    normalize_masked_llm_settings_secrets,
)

if TYPE_CHECKING:
    from magi.config.models import LLMSettings

logger = get_logger(__name__)

# Persona preview replies are short; cap output so a chatty model can't run long.
_PREVIEW_MAX_TOKENS = 512

# The persona loader resolves a (seed_slug, locale) pair to a complete config.
PersonaLoaderDep = Callable[[], Callable[[str, str], PersonalityConfig]]
# Both LLM deps accept an optional unsaved override (onboarding sends its
# not-yet-persisted config so the preview can run before the user saves).
LLMCallDep = Callable[["Optional[LLMSettings]"], Callable[..., AsyncIterator[str]]]
CoreModelDep = Callable[["Optional[LLMSettings]"], str]


def _normalize_llm_override(
    llm_override: "LLMSettings | None",
) -> "LLMSettings | None":
    """Restore backend-owned credentials before resolving a temporary adapter."""
    if llm_override is None or not llm_settings_have_masked_secrets(llm_override):
        return llm_override
    return normalize_masked_llm_settings_secrets(llm_override, get_config())


def build_default_chat_preview_router(
    *,
    persona_loader_dep: PersonaLoaderDep,
    llm_call_dep: LLMCallDep,
    core_model_dep: CoreModelDep,
    relationship_dep: Callable[[], TrialRuntime] | None = None,
) -> APIRouter:
    """Construct the router given dependency callables.

    Mount with ``prefix='/api'`` in production (final paths: `/api/chat/preview`)
    or without prefix in tests that POST to `/chat/preview` directly.
    """
    router = APIRouter()

    @router.post("/chat/preview", response_model_exclude_none=True)
    async def chat_preview(request: PreviewMessageRequest) -> PreviewMessageResponse:
        try:
            with usage_only_diagnostics("personality:preview"):
                async with stream_scope(None):
                    return await preview(request)
        except TrialExpired:
            raise HTTPException(status_code=409, detail="Preview context changed") from None
        except TrialUnavailable:
            raise HTTPException(status_code=503, detail="Relationship preview unavailable") from None

    async def preview(request: PreviewMessageRequest) -> PreviewMessageResponse:
        logger.info(
            "chat_preview.request",
            seed_slug=request.seed_slug,
            locale=request.locale,
            persona_override=request.persona_override is not None,
            history_turns=len(request.history),
            has_llm_override=request.llm_override is not None,
        )
        # Exactly one persona source is required.
        if request.persona_override is None and not request.seed_slug:
            raise HTTPException(
                status_code=400,
                detail="either seed_slug or persona_override is required",
            )

        # Resolve the normal first-chat prompt + core model up front so we can return 400
        # for an unknown seed or a config (override or persisted) with no core
        # model selected — instead of leaking a 500 mid-stream.
        try:
            trial = request.trial
            language = (ConversationLanguage.configured() if trial
                        else ConversationLanguage(request.communication_language, request.locale))
            if request.persona_override is not None:
                if trial:
                    require_persona_minimum(request.persona_override.model_dump())
                persona_config = PersonalityConfig.from_dict(
                    request.persona_override.model_dump()
                )
            else:
                resolve_persona = persona_loader_dep()
                # Raises ValueError → 400 if the seed is unknown.
                persona_config = resolve_persona(request.seed_slug, language.locale)

            history = [(turn.role, turn.content) for turn in request.history]
            relationship = None
            if trial and trial.mode == "current":
                if (not relationship_dep or not trial.persona_id or trial.expected_updated_at is None
                        or not trial.presentation_locale):
                    raise TrialUnavailable
                source = TrialSource(trial.persona_id, trial.expected_updated_at, trial.presentation_locale)
                relationship = TrialRelationship(relationship_dep(), source, persona_config, language, trial.category)
                await relationship.prepare(history, trial.history_key)

            with relationship.reading() if relationship else nullcontext():
                prompt_package = await build_preview_prompt_package(
                    persona_config=persona_config,
                    user_message=request.message.content,
                    conversation_language=language,
                    task_category=trial.category if trial else "chat",
                    simulated_stage=trial.mode if trial and trial.mode in ("familiar", "close") else None,
                    relationship=relationship,
                )
            if relationship:
                await relationship.verify(prompt_package)
            llm_override = _normalize_llm_override(request.llm_override)
            core_model = core_model_dep(llm_override)
            receipt = None
            if trial:
                inputs = TrialInputs.capture(
                    package=prompt_package, llm=get_config().llm, model=core_model, language=language,
                    mode=trial.mode, category=trial.category,
                    history=history, context_revision=relationship.revision if relationship else "",
                    message=request.message.content,
                )
                prior = trial.compare_with
                if prior and prior.context_key != inputs.context_key:
                    raise HTTPException(status_code=409, detail="Preview context changed")
                plan = prompt_package.prompt_context.self_memory.persona_turn_plan
                receipt = TrialReceipt(
                    context_key=inputs.context_key, input_key=inputs.input_key,
                    active_register=plan.register, stage=plan.closeness_stage,
                    unchanged=bool(prior and prior.input_key == inputs.input_key and not trial.resample),
                )
                if receipt.unchanged:
                    return PreviewMessageResponse(segments=[], trial=receipt)
            llm_call = llm_call_dep(llm_override)
            if relationship:
                llm_call = partial(llm_call, before_dispatch=partial(relationship.verify, prompt_package))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        chunks: list[str] = []
        async for chunk in run_preview(
            PreviewMode(
                seed_slug=request.seed_slug or "", core_model=core_model,
                receipt_locale=language.catalog_locale(request.message.content),
            ),
            history=[
                PreviewMessage(role=t.role, content=t.content)
                for t in request.history
            ],
            message=PreviewMessage(
                role=request.message.role, content=request.message.content
            ),
            system_prompt=prompt_package.system_prompt,
            runtime_world_state=prompt_package.runtime_world_state,
            working_context=prompt_package.working_context,
            invoke_llm=llm_call,
        ):
            chunks.append(chunk)

        delivery = await _build_preview_delivery("".join(chunks))
        if relationship and receipt:
            await relationship.verify(prompt_package)
            answer = delivery.reaction_emoji or "\n".join(item.content for item in delivery.segments)
            receipt.history_key = relationship.next_key(history, request.message.content, answer)
        delivery.trial = receipt
        return delivery

    return router


# ---------------------------------------------------------------------------
# Production dependency wiring
# ---------------------------------------------------------------------------


def _resolve_persona_config(seed_slug: str, locale: str) -> PersonalityConfig:
    """Load a complete bundled persona preset for normal prompt assembly.

    Reads ``personalities/{locale}/{seed_slug}.json`` directly — the same file
    the onboarding seed-previews list is built from
    (:func:`magi.personality.persona_seed.list_seed_previews`) — so any slug the
    UI can show is resolvable here, even before the persona registry has been
    seeded (which only happens at the end of onboarding).
    """
    from magi.personality.persona_seed import load_preset

    return load_preset(seed_slug, locale)


async def _build_preview_delivery(
    response_text: str,
) -> PreviewMessageResponse:
    """Consume whole-reply expressions before planning visible bubbles."""
    try:
        expression = parse_chat_expression(response_text)
        if SEGMENT_SENTINEL in response_text and any(
            parse_chat_expression(part) is not None for part in split_on_sentinel(response_text)
        ):
            raise ValueError("A preview expression cannot be a bubble segment.")
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Invalid preview expression.") from exc
    if expression is not None:
        if expression.sticker_id is not None:
            raise HTTPException(status_code=502, detail="Stickers are unavailable in preview.")
        return PreviewMessageResponse(segments=[], reaction_emoji=expression.emoji)

    plan = await ResponseRhythmPlanner().plan(
        response_text=response_text,
        streamed=False,
    )
    if plan is not None:
        return PreviewMessageResponse(
            segments=[
                PreviewDeliverySegment(content=segment.content, delay_ms=segment.delay_ms)
                for segment in plan.segments
            ]
        )
    visible_text = strip_segmentation_sentinel(response_text)
    if not visible_text.strip():
        raise HTTPException(status_code=502, detail="Empty preview response.")
    return PreviewMessageResponse(segments=[PreviewDeliverySegment(content=visible_text, delay_ms=0)])


def _default_persona_loader_dep() -> Callable[[str, str], PersonalityConfig]:
    return _resolve_persona_config


async def _stream_preview_text(
    bridge: Any,
    *,
    system_prompt: str,
    messages: list[dict],
) -> AsyncIterator[str]:
    """Yield only the visible assistant text from a provider-bridge stream.

    Preview chat runs the core model with **thinking disabled**
    (``ThinkingDepth.NONE``) and streaming on, mirroring the design: a quick,
    voice-only reply with no deep reasoning. The bridge separates reasoning
    from visible content, so we forward only ``text_delta`` events (dropping
    ``reasoning_delta`` / ``usage``).
    """
    from magi.config.models import ThinkingDepth

    async for event in bridge.chat_response_stream(
        system_prompt=system_prompt,
        messages=messages,
        max_tokens=_PREVIEW_MAX_TOKENS,
        thinking_depth=ThinkingDepth.NONE,
    ):
        if getattr(event, "kind", None) == "text_delta" and getattr(event, "text", None):
            yield event.text


def _default_llm_call_dep(
    llm_override: "LLMSettings | None" = None,
) -> Callable[..., AsyncIterator[str]]:
    """Return an async callable that streams visible reply text for the preview.

    The shape required by :func:`magi.chat_preview.run_preview` is
    ``(*, system_prompt, messages, model) -> AsyncIterator[str]``.

    The core adapter is resolved *eagerly* from the override (or persisted
    config when ``llm_override`` is ``None``) via
    :func:`magi.llm.draft.resolve_adapter_for_scenario`, then wrapped in a
    :class:`~magi.llm.provider_bridge.LLMProviderBridge` so the call goes through
    the same provider-options path the real chat uses — crucially, this lets us
    pass ``ThinkingDepth.NONE`` to disable reasoning (the raw adapter has no
    thinking control, so reasoning models were running slow). Resolving eagerly
    lets a missing selection/provider surface as a 400 (the caller wraps this in
    ``try/except ValueError``) rather than a 500 mid-stream.
    """
    from magi.config.models import LLMScenario
    from magi.llm.draft import resolve_adapter_for_scenario
    from magi.llm.provider_bridge import LLMProviderBridge

    adapter = resolve_adapter_for_scenario(
        LLMScenario.CORE, llm_settings=llm_override
    )
    async def invoke(
        *, system_prompt: str, messages: list[dict], model: str,
        before_dispatch: Callable[[], Awaitable[None]] | None = None,
    ) -> AsyncIterator[str]:
        bridge = (LLMProviderBridge(adapter, before_dispatch=before_dispatch)
                  if before_dispatch else LLMProviderBridge(adapter))
        started = time.monotonic()
        first_token_at: float | None = None
        char_count = 0
        logger.info(
            "chat_preview.invoke.start",
            model=model,
            provider=getattr(adapter, "provider_name", None),
            message_count=len(messages),
            thinking="none",
            streaming=True,
            override=bool(llm_override),
        )
        try:
            async for text in _stream_preview_text(
                bridge, system_prompt=system_prompt, messages=messages
            ):
                if first_token_at is None:
                    first_token_at = time.monotonic()
                    logger.info(
                        "chat_preview.invoke.first_token",
                        ttft_ms=round((first_token_at - started) * 1000),
                    )
                char_count += len(text)
                yield text
        except (TrialExpired, TrialUnavailable):
            raise
        except Exception as exc:
            logger.warning("chat_preview.invoke.failed", error_type=type(exc).__name__)
            raise HTTPException(status_code=502, detail="Preview model call failed") from None
        finally:
            logger.info(
                "chat_preview.invoke.done",
                total_ms=round((time.monotonic() - started) * 1000),
                ttft_ms=(
                    round((first_token_at - started) * 1000)
                    if first_token_at is not None
                    else None
                ),
                chars=char_count,
            )

    return invoke


def _default_core_model_dep(llm_override: "LLMSettings | None" = None) -> str:
    """Return the ``core`` scenario's currently-selected model id.

    Reads from the unsaved ``llm_override`` when present (onboarding), else the
    persisted config.
    """
    from magi.config import get_config
    from magi.config.models import LLMScenario

    settings = llm_override or get_config().llm
    selection = settings.selections.get(LLMScenario.CORE.value)
    if selection is None or not str(getattr(selection, "model", "") or "").strip():
        raise ValueError("core LLM scenario has no model selected")
    return str(selection.model).strip()


def _default_relationship_dep() -> TrialRuntime:
    from magi.api.runtime_dependencies import get_api_runtime_dependencies
    from magi.chat.provider import get_chat_store
    from magi.personality.persona_journal_service import get_persona_journal_service

    journal = get_persona_journal_service()
    if not journal or get_api_runtime_dependencies().full_clear_recovery_pending:
        raise TrialUnavailable
    try:
        store = get_chat_store()
    except (RuntimeError, KeyError) as exc:
        raise TrialUnavailable from exc

    def available() -> bool:
        return (not get_api_runtime_dependencies().full_clear_recovery_pending
                and journal is get_persona_journal_service() and store is get_chat_store())

    return TrialRuntime(journal, store, available)


def _build_production_chat_preview_router() -> APIRouter:
    """Construct the chat preview router wired to live deps."""
    return build_default_chat_preview_router(
        persona_loader_dep=_default_persona_loader_dep,
        llm_call_dep=_default_llm_call_dep,
        core_model_dep=_default_core_model_dep,
        relationship_dep=_default_relationship_dep,
    )


# Module-level router used by the public route filter in
# :mod:`magi.api.routes`. Constructed at import time so that
# ``_PUBLIC_ROUTE_METHODS`` can match its registered paths.
chat_preview_router: APIRouter = _build_production_chat_preview_router()


__all__ = [
    "build_default_chat_preview_router",
    "chat_preview_router",
]
