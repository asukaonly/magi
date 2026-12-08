"""System configuration API router."""

from __future__ import annotations

import asyncio
from contextvars import ContextVar
from importlib import import_module
from pathlib import Path
from typing import Any, Callable, Coroutine, Dict, List, Literal, Optional

from ...config.yaml_registry import safe_load_yaml
from fastapi import APIRouter, HTTPException, Request

from ... import i18n as core_i18n
from ...config.loader import config_write_guard, get_config, get_config_file_path, get_loader, get_user_preference, reload_config, save_config
from magi.core.runtime_bindings import require_runtime_command_queue
from ...events.contracts import RefreshLLMConfigCommand
from ...core.logger import get_logger
from ...core.secret_store import get_secret_store
from ...config.memory_models import (
    DEFAULT_PRIVACY_BLOCKED_DOMAIN_PATTERNS,
    DEFAULT_PRIVACY_BLOCKED_PATH_PATTERNS,
    PrivacyFilterSettings,
)
from ...memory.privacy_filter import (
    evaluate_source_privacy,
    is_active_chat_llm_local,
    redact_cloud_egress_text,
)
from ...config.embedding_coordination import (
    embedding_execution_signature,
    get_embedding_config_update_lock,
    pause_rebuilds_for_embedding_config_change,
)
from ...memory.embedding.vector_admin import (
    build_embedding_config_preflight,
    get_embedding_rebuild_manager as _resolve_embedding_rebuild_manager,
)
from ..services.revisions import require_snapshot_revision, snapshot_revision
from ..services.config_onboarding import (
    build_onboarding_template as _build_onboarding_template_service,
    load_quick_mode_personality,
    quick_mode_personality_locale_candidates,
    quick_mode_personality_seed_slug,
    quick_mode_personality_sort_key,
    read_onboarding_completed,
    resolve_personality_language_code,
)
from ..services.config_secrets import (
    is_masked_api_key,
    mask_system_config_secrets,
)
from ..services.llm_testing_service import get_llm_provider_registry as _load_llm_provider_registry
from .config_update_paths import (
    build_full_update_paths as _build_full_update_paths,
    build_onboarding_update_paths as _build_onboarding_update_paths,
    normalize_masked_config_secrets as _normalize_masked_config_secrets,
)
from .config_response_builders import (
    build_llm_config_model as _build_llm_config_model,
    build_memory_config as _build_memory_config,
    load_full_personality as _load_full_personality,
)
from .config_schemas import (
    AgentConfigModel,
    ConfigResponse,
    DiagnosticsConfigModel,
    FullPersonalityConfigModel,
    LanguagePreferenceUpdateRequest,
    NetworkProxyConfigModel,
    OnboardingConfigUpdateRequest,
    OnboardingStatusDataModel,
    OnboardingStatusResponse,
    OnboardingTemplateDataModel,
    OnboardingTemplateResponse,
    PersonalitySettingsModel,
    PrivacyFilterTestDataModel,
    PrivacyFilterTestRequest,
    PrivacyFilterTestResponse,
    SecretStorageStatusModel,
    SecurityStatusDataModel,
    SecurityStatusResponse,
    SystemConfigModel,
    TestTelegramConnectionRequest,
    TestTelegramConnectionResponse,
    TimelineConfigModel,
    UserPreferencesModel,
)

logger = get_logger(__name__)
config_router = APIRouter()
ONBOARDING_RUNTIME_INIT_RESPONSE_BUDGET_SECONDS = 8.0
ONBOARDING_RUNTIME_REFRESH_RESPONSE_BUDGET_SECONDS = 3.0
_ONBOARDING_WRITE_LOCK = get_embedding_config_update_lock()


def _read_raw_yaml() -> Dict[str, Any]:
    config_path: Path = get_config_file_path()
    loader = get_loader()
    if loader is not None and loader.get_config_path() == config_path:
        return loader.get_raw_value()
    if not config_path.exists():
        return {}
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            return safe_load_yaml(f) or {}
    except Exception:
        logger.exception("Failed to read raw config file")
        return {}


def _read_onboarding_completed() -> bool:
    return read_onboarding_completed(get_config_file_path())


def _get_onboarding_completed_or_error(request: Request) -> bool:
    try:
        return _read_onboarding_completed()
    except Exception as exc:
        logger.exception("Failed to read persisted onboarding status")
        raise HTTPException(
            status_code=500,
            detail=_t(
                request,
                "config.onboarding.status_read_failed",
                "Failed to read onboarding status",
            ),
        ) from exc


def _ensure_onboarding_incomplete(request: Request) -> None:
    if _get_onboarding_completed_or_error(request):
        raise HTTPException(
            status_code=409,
            detail=_t(
                request,
                "config.onboarding.already_completed",
                "Onboarding has already been completed",
            ),
        )


def _request_language(request: Request) -> str | None:
    return request.headers.get("Accept-Language") or None


def _t(request: Request, key: str, fallback: str, **kwargs: Any) -> str:
    return core_i18n.t(key, language=_request_language(request), fallback=fallback, **kwargs)


def _build_system_config(mask_secrets: bool = True) -> SystemConfigModel:
    runtime_config = get_config()
    raw = _read_raw_yaml()
    registry = _load_llm_provider_registry()

    preferences_data = raw.get("preferences", {})
    network_data = raw.get("network", {})
    diagnostics_data = raw.get("diagnostics", {})

    config = SystemConfigModel(
        agent=AgentConfigModel(
            name=runtime_config.agent.name,
            description=raw.get("agent", {}).get("description", "Magi AI Agent Framework"),
        ),
        llm=_build_llm_config_model(
            runtime_config=runtime_config,
            raw_llm=raw.get("llm", {}) if isinstance(raw.get("llm"), dict) else {},
            registry=registry,
        ),
        speech=runtime_config.speech,
        memory=_build_memory_config(raw, runtime_config),
        preferences=UserPreferencesModel(**preferences_data),
        network=NetworkProxyConfigModel(**network_data),
        diagnostics=DiagnosticsConfigModel(**diagnostics_data),
        personality=_load_full_personality(),
        personalitySettings=PersonalitySettingsModel(
            background_reflection_enabled=runtime_config.agent.personality.enable_background_reflection,
            proactive_sharing_enabled=runtime_config.agent.personality.enable_proactive_sharing,
            reflection_daily_limit=runtime_config.agent.personality.reflection_daily_limit,
            state_memory_enabled=bool(
                getattr(runtime_config.agent.personality, "enable_state_memory", True)
            ),
            state_transition_enabled=bool(
                getattr(runtime_config.agent.personality, "enable_state_transition", True)
            ),
        ).normalized(),
        skills=list(runtime_config.tools.skills),
        timeline=TimelineConfigModel(
            **(raw.get("timeline", {}) if isinstance(raw.get("timeline"), dict) else {})
        ),
    )
    config.revision = snapshot_revision(config.model_dump(mode="json", exclude={"revision"}))
    return mask_system_config_secrets(config) if mask_secrets else config


def _build_update_paths(
    config: SystemConfigModel, *, current_config: SystemConfigModel | None = None
) -> Dict[str, Any]:
    if current_config is None:
        current_config = _build_system_config(mask_secrets=False)
        config = _normalize_masked_secrets(config)
    target_updates = _build_full_update_paths(config)
    current_updates = _build_full_update_paths(current_config.model_copy(deep=True))

    return {
        path: value for path, value in target_updates.items() if current_updates.get(path) != value
    }


def _build_onboarding_snapshot(mask_secrets: bool = True) -> SystemConfigModel:
    """Scope onboarding edits to the settings this flow actually owns."""
    config = _build_system_config(mask_secrets=False)
    config.revision = snapshot_revision({
        "llm": config.llm.model_dump(mode="json"),
        "language": config.preferences.language,
        "completed": config.preferences.onboarding_completed,
    })
    return mask_system_config_secrets(config) if mask_secrets else config


def _normalize_masked_secrets(config: SystemConfigModel) -> SystemConfigModel:
    return _normalize_masked_config_secrets(config, get_config())


def _embedding_execution_signature(config: Any) -> Dict[str, Any]:
    return embedding_execution_signature(config)


def _get_embedding_rebuild_manager() -> Any:
    return _resolve_embedding_rebuild_manager()


async def _enqueue_runtime_llm_refresh_command(*, reason: str) -> None:
    """Notify the runtime worker process to reload and refresh its LLM config."""
    try:
        queue = require_runtime_command_queue()
    except RuntimeError:
        logger.info(
            "Runtime command queue unavailable during LLM refresh notification", reason=reason
        )
        return

    await queue.enqueue_refresh_llm_config(
        RefreshLLMConfigCommand(
            source="config_api",
            reason=reason,
        )
    )


async def _enqueue_runtime_channels_refresh_command(*, reason: str) -> None:
    """Notify the runtime worker process to restart channel adapters."""
    try:
        queue = require_runtime_command_queue()
    except RuntimeError:
        logger.info(
            "Runtime command queue unavailable during channels refresh notification", reason=reason
        )
        return

    from ...events.contracts import RefreshChannelsCommand

    await queue.enqueue_refresh_channels(
        RefreshChannelsCommand(
            source="config_api",
            reason=reason,
        )
    )


def _log_deferred_runtime_task_result(task: asyncio.Task[None], *, operation: str) -> None:
    try:
        task.result()
    except asyncio.CancelledError:
        logger.info("Deferred runtime operation was cancelled", operation=operation)
    except Exception:
        logger.exception("Deferred runtime operation failed", operation=operation)


async def _run_with_response_budget(
    coro: Coroutine[Any, Any, None],
    *,
    operation: str,
    timeout_seconds: float,
) -> None:
    task = asyncio.create_task(coro)
    try:
        await asyncio.wait_for(asyncio.shield(task), timeout=timeout_seconds)
    except asyncio.TimeoutError:
        logger.warning(
            "Runtime operation is still running after configuration update response budget",
            operation=operation,
            timeout_seconds=timeout_seconds,
        )
        task.add_done_callback(
            lambda done: _log_deferred_runtime_task_result(done, operation=operation)
        )
    except asyncio.CancelledError:
        task.cancel()
        raise
    except Exception:
        logger.exception(
            "Runtime operation failed during configuration update", operation=operation
        )


_refresh_paths: ContextVar[frozenset[str] | None] = ContextVar("config_refresh_paths", default=None)


def _runtime_ready() -> bool:
    from ...bootstrap.backend import _is_runtime_initialized
    return _is_runtime_initialized()


def _affects(paths: frozenset[str], *sections: str) -> bool:
    return any(path == section or path.startswith(section + ".") for path in paths for section in sections)


async def _refresh_or_initialize_runtime_after_config_update(
    *,
    reason: str,
) -> None:
    """Reconcile the latest persisted configuration through the lifecycle owner."""
    from ...bootstrap import initialize_agent_runtime
    paths = _refresh_paths.get()
    deferred = not _runtime_ready()
    if not deferred and (paths is None or _affects(paths, "agent.memory.l0")):
        from ...core.runtime_bindings import get_optional_agent_runtime

        runtime = get_optional_agent_runtime()
        service = runtime.get_post_turn_understanding_service() if runtime is not None else None
        if service is not None and service.scheduler is not None:
            service.scheduler.notify_config_changed()
    if not deferred and (paths is None or _affects(
        paths, "agent.personality.enable_background_reflection", "agent.personality.enable_state_memory"
    )):
        from ...bootstrap.persona_reflection import refresh_persona_reflection_schedule
        from ...core.container import optional_binding

        scheduler = optional_binding("scheduler_service")
        if scheduler is not None:
            await refresh_persona_reflection_schedule(scheduler)
    if paths is not None and not deferred and not _affects(
        paths, "llm", "network", "agent.memory", "speech", "plugins", "lifecycle", "tools"
    ):
        return
    await _run_with_response_budget(
        initialize_agent_runtime(),
        operation=f"initialize_agent_runtime_after_{reason}",
        timeout_seconds=ONBOARDING_RUNTIME_INIT_RESPONSE_BUDGET_SECONDS,
    )

    if paths is not None and not deferred and not _affects(paths, "llm", "network"):
        return
    await _run_with_response_budget(
        _enqueue_runtime_llm_refresh_command(reason=reason),
        operation=f"enqueue_runtime_llm_refresh_after_{reason}",
        timeout_seconds=ONBOARDING_RUNTIME_REFRESH_RESPONSE_BUDGET_SECONDS,
    )


async def _persist_config_update(
    *,
    prepare_update: Callable[[], tuple[Dict[str, Any], Any]],
    reason: str,
    save_error_detail: str,
    before_save: Callable[[], None] | None = None,
    before_commit: Callable[[], None] | None = None,
    read_receipt: Callable[[], SystemConfigModel] | None = None,
    unchanged_receipt: Callable[[], SystemConfigModel] | None = None,
) -> SystemConfigModel:
    """Serialize config persistence with any affected vector rebuild."""

    async with _ONBOARDING_WRITE_LOCK:
        if before_save is not None:
            before_save()
        with config_write_guard():
            updates, proposed_config = prepare_update()
            current_config = get_config()
        embedding_changed = (
            embedding_execution_signature(current_config) != embedding_execution_signature(proposed_config)
        )
        async with pause_rebuilds_for_embedding_config_change(
            current_config=current_config,
            proposed_config=proposed_config,
            manager_factory=_get_embedding_rebuild_manager,
        ):
            with config_write_guard():
                if before_commit is not None:
                    before_commit()
                if unchanged_receipt and not updates and not embedding_changed and _runtime_ready():
                    return unchanged_receipt()
                if not save_config(updates):
                    raise HTTPException(status_code=500, detail=save_error_detail)
                reload_config()
                receipt = (read_receipt or _build_system_config)()
            token = _refresh_paths.set(frozenset(updates) if reason == "config_updated" else None)
            try:
                await _refresh_or_initialize_runtime_after_config_update(reason=reason)
            finally:
                _refresh_paths.reset(token)
            return receipt


def _is_masked_api_key(api_key: Optional[str]) -> bool:
    return is_masked_api_key(api_key)


def _build_onboarding_template() -> SystemConfigModel:
    return _build_onboarding_template_service()


def _resolve_personality_language_code(language: str) -> str:
    return resolve_personality_language_code(language)


def _quick_mode_personality_locale_candidates(language: str) -> List[str]:
    return quick_mode_personality_locale_candidates(language)


def _quick_mode_personality_sort_key(
    preset_file: Path, payload: Dict[str, Any]
) -> tuple[int, int, str, str]:
    return quick_mode_personality_sort_key(preset_file, payload)


def _quick_mode_personality_seed_slug(language: str, scenario: Optional[str]) -> Optional[str]:
    return quick_mode_personality_seed_slug(_resolve_personality_language_code(language), scenario)


def _load_quick_mode_personality(
    language: str,
    scenario: Optional[str] = None,
) -> Optional[FullPersonalityConfigModel]:
    return load_quick_mode_personality(language, scenario)


@config_router.get("/", response_model=ConfigResponse)
async def get_config_endpoint(request: Request):
    return ConfigResponse(
        success=True,
        message=_t(request, "config.messages.loaded", "Configuration loaded"),
        data=_build_system_config(),
    )


@config_router.put("/", response_model=ConfigResponse)
async def update_config(request: Request, config: SystemConfigModel):
    try:

        baseline_runtime = None
        baseline_registry = None
        current_snapshot: SystemConfigModel
        channels_changed = False

        def prepare_update() -> tuple[Dict[str, Any], SystemConfigModel]:
            nonlocal baseline_runtime, baseline_registry, current_snapshot, channels_changed
            baseline_runtime = get_config()
            baseline_registry = _load_llm_provider_registry()
            current_snapshot = _build_system_config(mask_secrets=False)
            require_snapshot_revision(config.revision, current_snapshot.revision)
            config.preferences.onboarding_completed = _get_onboarding_completed_or_error(request)
            config.preferences.language = core_i18n.app_language_code(get_user_preference("language", "zh"))
            with core_i18n.language_context(_request_language(request)):
                try:
                    proposed = _normalize_masked_secrets(config)
                    updates = _build_update_paths(proposed, current_config=current_snapshot)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
            channels_changed = _affects(frozenset(updates), "network", "plugins", "llm.providers") or (
                "llm.selections" in updates and proposed.llm.selections.get("core") != current_snapshot.llm.selections.get("core")
            )
            return updates, proposed

        def verify_revision() -> None:
            if (get_config() is not baseline_runtime or _load_llm_provider_registry() is not baseline_registry
                    or _load_full_personality() != current_snapshot.personality):
                require_snapshot_revision(config.revision, _build_system_config().revision)

        receipt = await _persist_config_update(
            prepare_update=prepare_update,
            reason="config_updated",
            before_commit=verify_revision,
            unchanged_receipt=lambda: mask_system_config_secrets(current_snapshot),
            save_error_detail=_t(
                request,
                "config.errors.save_failed",
                "Failed to save config",
            ),
        )
        if channels_changed:
            await _enqueue_runtime_channels_refresh_command(reason="config_updated")
        return ConfigResponse(
            success=True,
            message=_t(request, "config.messages.updated", "Configuration updated"),
            data=receipt,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to update config")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@config_router.put("/preferences/language", response_model=ConfigResponse)
async def update_language_preference(
    request: Request,
    payload: LanguagePreferenceUpdateRequest,
):
    try:
        language = core_i18n.app_language_code(payload.language)
        if not save_config({"preferences.language": language}):
            raise HTTPException(
                status_code=500,
                detail=_t(request, "config.errors.save_failed", "Failed to save config"),
            )
        reload_config()
        return ConfigResponse(
            success=True,
            message=_t(request, "config.messages.updated", "Configuration updated"),
            data=_build_system_config(),
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to update language preference")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@config_router.post("/embedding-preflight")
async def embedding_config_preflight(request: Request, config: SystemConfigModel):
    try:
        proposed_config = _normalize_masked_secrets(config)
        data = await build_embedding_config_preflight(
            current_config=get_config(),
            proposed_config=proposed_config,
        )
        return {
            "success": True,
            "message": _t(
                request, "config.messages.embedding_preflight", "Embedding configuration checked"
            ),
            "data": data,
        }
    except Exception as exc:
        logger.exception("Failed to check embedding config preflight")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@config_router.get("/template", response_model=ConfigResponse)
async def get_config_template(request: Request):
    return ConfigResponse(
        success=True,
        message=_t(request, "config.messages.template", "Configuration template"),
        data=SystemConfigModel(),
    )


@config_router.post("/test", response_model=ConfigResponse)
async def test_config(request: Request, config: SystemConfigModel):
    core_selection = config.llm.selections.get("core")
    if not core_selection:
        return ConfigResponse(
            success=False,
            message=_t(
                request, "config.validation.llm_selections_required", "LLM selections are required"
            ),
            data=None,
        )
    optional_auxiliary = config.llm.selections.get("auxiliary")
    for selection in (core_selection, optional_auxiliary):
        if selection is None:
            continue
        if bool(selection.provider_id) != bool(selection.model):
            return ConfigResponse(
                success=False,
                message=_t(
                    request,
                    "config.validation.llm_provider_model_together",
                    "LLM provider and model must be set together",
                ),
                data=None,
            )
    return ConfigResponse(
        success=True,
        message=_t(request, "config.messages.valid", "Configuration valid"),
        data=mask_system_config_secrets(config),
    )


@config_router.get("/onboarding-template", response_model=OnboardingTemplateResponse)
async def get_onboarding_template(request: Request):
    _ensure_onboarding_incomplete(request)
    template = _build_onboarding_template()
    with config_write_guard():
        snapshot = _build_onboarding_snapshot()
    template.llm = snapshot.llm
    template.preferences.language = snapshot.preferences.language
    template.revision = snapshot.revision
    return OnboardingTemplateResponse(
        success=True,
        message=_t(request, "config.onboarding.template_loaded", "Onboarding template loaded"),
        data=OnboardingTemplateDataModel(
            config=template,
        ),
    )


@config_router.get("/onboarding-status", response_model=OnboardingStatusResponse)
async def get_onboarding_status(request: Request):
    completed = _get_onboarding_completed_or_error(request)
    return OnboardingStatusResponse(
        success=True,
        message=_t(request, "config.onboarding.status_loaded", "Onboarding status loaded"),
        data=OnboardingStatusDataModel(completed=completed),
    )


@config_router.put("/onboarding-draft", response_model=ConfigResponse)
async def update_onboarding_draft(
    request: Request,
    payload: OnboardingConfigUpdateRequest,
):
    try:

        def prepare_update() -> tuple[Dict[str, Any], SystemConfigModel]:
            require_snapshot_revision(payload.revision, _build_onboarding_snapshot().revision)
            draft = SystemConfigModel(llm=payload.llm)
            draft.preferences.language = payload.language
            with core_i18n.language_context(_request_language(request)):
                normalized = _normalize_masked_secrets(draft)
                updates = _build_onboarding_update_paths(normalized, complete=False)
            proposed_config = _build_system_config(mask_secrets=False).model_copy(
                update={"llm": normalized.llm},
                deep=True,
            )
            return updates, proposed_config

        receipt = await _persist_config_update(
            prepare_update=prepare_update,
            reason="onboarding_draft_updated",
            before_commit=lambda: require_snapshot_revision(payload.revision, _build_onboarding_snapshot().revision),
            read_receipt=_build_onboarding_snapshot,
            save_error_detail=_t(
                request,
                "config.onboarding.save_failed",
                "Failed to save onboarding configuration",
            ),
            before_save=lambda: _ensure_onboarding_incomplete(request),
        )
        return ConfigResponse(
            success=True,
            message=_t(request, "config.onboarding.draft_saved", "Onboarding draft saved"),
            data=receipt,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to update onboarding draft")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@config_router.post("/channels/telegram/test", response_model=TestTelegramConnectionResponse)
async def test_telegram_connection(request: Request, payload: TestTelegramConnectionRequest):
    """Test Telegram bot token + proxy by calling getMe."""
    if not payload.bot_token or is_masked_api_key(payload.bot_token):
        raise HTTPException(
            status_code=400,
            detail=_t(
                request, "config.telegram.valid_bot_token_required", "A valid bot token is required"
            ),
        )

    try:
        import httpx  # noqa: F401

        telegram_module = import_module("telegram")
        telegram_request_module = import_module("telegram.request")
        Bot = telegram_module.Bot
        HTTPXRequest = telegram_request_module.HTTPXRequest
    except ImportError:
        raise HTTPException(
            status_code=500,
            detail=_t(
                request,
                "config.telegram.dependency_missing",
                "python-telegram-bot is not installed",
            ),
        ) from None

    proxy_url = payload.proxy.strip() or None
    if not proxy_url:
        try:
            cfg = get_config()
            proxy_url = cfg.network.proxy_url()
        except Exception:
            pass

    try:
        request = HTTPXRequest(proxy=proxy_url, connect_timeout=10, read_timeout=10)
        bot = Bot(token=payload.bot_token, request=request)
        async with bot:
            me = await bot.get_me()
        return TestTelegramConnectionResponse(
            success=True,
            message=_t(
                request,
                "config.telegram.connected",
                "Connected to @{username}",
                username=me.username,
            ),
            bot_username=me.username or "",
            bot_id=me.id,
        )
    except Exception as exc:
        return TestTelegramConnectionResponse(
            success=False,
            message=str(exc),
        )


@config_router.post("/onboarding-complete", response_model=ConfigResponse)
async def complete_onboarding(
    request: Request,
    payload: OnboardingConfigUpdateRequest,
):
    try:

        def prepare_update() -> tuple[Dict[str, Any], SystemConfigModel]:
            require_snapshot_revision(payload.revision, _build_onboarding_snapshot().revision)
            config = SystemConfigModel(llm=payload.llm)
            config.preferences.language = payload.language
            with core_i18n.language_context(_request_language(request)):
                normalized = _normalize_masked_secrets(config)
                updates = _build_onboarding_update_paths(normalized, complete=True)
            proposed_config = _build_system_config(mask_secrets=False).model_copy(
                update={"llm": normalized.llm},
                deep=True,
            )
            return updates, proposed_config

        receipt = await _persist_config_update(
            prepare_update=prepare_update,
            reason="onboarding_completed",
            before_commit=lambda: require_snapshot_revision(payload.revision, _build_onboarding_snapshot().revision),
            read_receipt=_build_onboarding_snapshot,
            save_error_detail=_t(
                request,
                "config.onboarding.save_failed",
                "Failed to save onboarding configuration",
            ),
            before_save=lambda: _ensure_onboarding_incomplete(request),
        )

        # Clients seed and activate a persona through the persona API before
        # completing setup; configuration persistence does not create personas.

        return ConfigResponse(
            success=True,
            message=_t(request, "config.onboarding.saved", "Onboarding configuration saved"),
            data=receipt,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to complete onboarding")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@config_router.get("/security-status", response_model=SecurityStatusResponse)
async def get_security_status():
    """Return active OS secret-storage status and privacy filter summary."""
    secret_status = get_secret_store().status()
    privacy_cfg = _build_system_config().memory.privacy_filter
    return SecurityStatusResponse(
        success=True,
        message="OK",
        data=SecurityStatusDataModel(
            secret_storage=SecretStorageStatusModel(
                backend=secret_status.backend,
                secure=secret_status.secure,
                detail=secret_status.detail,
            ),
            privacy_filter_enabled=privacy_cfg.enabled,
            default_action=privacy_cfg.default_action,
            redact_cloud_egress=privacy_cfg.redact_cloud_egress,
            blocked_domain_count=len(privacy_cfg.blocked_domain_patterns),
            blocked_path_count=len(privacy_cfg.blocked_path_patterns),
            default_blocked_domain_patterns=list(DEFAULT_PRIVACY_BLOCKED_DOMAIN_PATTERNS),
            default_blocked_path_patterns=list(DEFAULT_PRIVACY_BLOCKED_PATH_PATTERNS),
        ),
    )


@config_router.post("/privacy-filter/test", response_model=PrivacyFilterTestResponse)
async def test_privacy_filter(payload: PrivacyFilterTestRequest):
    """Dry-run privacy filter rules and cloud egress handling against a sample input."""
    evaluated_rules: Literal["draft", "saved"]
    if payload.privacy_filter is not None:
        evaluated_rules = "draft"
        settings = PrivacyFilterSettings(
            enabled=payload.privacy_filter.enabled,
            default_action=payload.privacy_filter.default_action,
            blocked_domain_patterns=list(payload.privacy_filter.blocked_domain_patterns),
            blocked_path_patterns=list(payload.privacy_filter.blocked_path_patterns),
            redact_cloud_egress=payload.privacy_filter.redact_cloud_egress,
        )
    else:
        evaluated_rules = "saved"
        active = _build_system_config().memory.privacy_filter
        settings = PrivacyFilterSettings(
            enabled=active.enabled,
            default_action=active.default_action,
            blocked_domain_patterns=list(active.blocked_domain_patterns),
            blocked_path_patterns=list(active.blocked_path_patterns),
            redact_cloud_egress=active.redact_cloud_egress,
        )

    metadata: Dict[str, Any] = {}
    if payload.url.strip():
        metadata["url"] = payload.url.strip()
    if payload.path.strip():
        metadata["path"] = payload.path.strip()

    decision = evaluate_source_privacy(
        source_name="privacy_test",
        content=payload.sample_text,
        metadata=metadata,
        settings=settings,
    )

    chat_llm_is_local = bool(is_active_chat_llm_local())
    sample_for_redaction = payload.sample_text or payload.url or payload.path
    cloud_egress_outcome: Literal[
        "not_ingested",
        "blocked_local_only",
        "local_chat_model",
        "sent_redacted",
        "sent_unchanged",
    ]
    if decision.action == "drop":
        cloud_egress_outcome = "not_ingested"
        redacted_text, was_redacted = "", False
    elif decision.action == "local_only":
        cloud_egress_outcome = "blocked_local_only"
        redacted_text, was_redacted = "", False
    elif chat_llm_is_local:
        cloud_egress_outcome = "local_chat_model"
        redacted_text, was_redacted = sample_for_redaction, False
    elif settings.enabled and settings.redact_cloud_egress and sample_for_redaction:
        redacted_text, was_redacted = redact_cloud_egress_text(sample_for_redaction)
        cloud_egress_outcome = "sent_redacted" if was_redacted else "sent_unchanged"
    else:
        redacted_text, was_redacted = sample_for_redaction, False
        cloud_egress_outcome = "sent_unchanged"

    return PrivacyFilterTestResponse(
        success=True,
        message="OK",
        data=PrivacyFilterTestDataModel(
            action=decision.action,
            matched_rule=decision.matched_rule,
            reason=decision.reason,
            evaluated_rules=evaluated_rules,
            chat_llm_is_local=chat_llm_is_local,
            cloud_egress_outcome=cloud_egress_outcome,
            redacted_text=redacted_text,
            was_redacted=was_redacted,
        ),
    )
