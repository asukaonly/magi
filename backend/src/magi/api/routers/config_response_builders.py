"""Builders for projecting runtime configuration into config API models."""

from __future__ import annotations

from typing import Any, Dict, Literal

from ...config.llm_registry import (
    LLMProviderRegistryModel,
    find_embedding_model_meta,
    resolve_embedding_dimension,
    resolve_llm_profile,
)
from ...config.memory_models import EmbeddingMode, PrivacyFilterSettings
from ...config.models import AppConfig, LLMCapabilitiesSettings, LLMScenario, effective_service_base_url
from ...llm.scenario_pool import scenario_selection
from ...memory.privacy_filter import evaluate_source_privacy, is_local_llm_endpoint, redact_cloud_egress_text
from ...core.logger import get_logger
from .config_schemas import (
    CrossEncoderConfigModel,
    EmbeddingConfigModel,
    EmbeddingLocalConfigModel,
    EntitySemanticEdgeConfigModel,
    FullPersonalityConfigModel,
    GraphSpreadingConfigModel,
    LLMConfigModel,
    LLMProviderConnectionConfigModel,
    LLMProviderImageGenerationConfigModel,
    LLMProviderConfigModel,
    LLMProviderServicesConfigModel,
    LLMProviderTTSConfigModel,
    LLMSelectionConfigModel,
    MemoryConfigModel,
    MemoryL0ConfigModel,
    MemoryL1ConfigModel,
    MemoryL2ConfigModel,
    MemoryL3ConfigModel,
    MemoryL4ConfigModel,
    MemoryRerankerConfigModel,
    PrivacyFilterConfigModel,
    PrivacyFilterTestDataModel,
    PrivacyRecipientSettings,
    RecipientBoundary,
    PrivacyFilterTestRequest,
    PrivacyFilterTestResponse,
    QueryExpansionConfigModel,
)
from .config_update_paths import selection_limits_from_registry_limits

logger = get_logger(__name__)


def build_memory_config(raw: Dict[str, Any], runtime_config: Any) -> MemoryConfigModel:
    memory_cfg = runtime_config.agent.memory
    return MemoryConfigModel(
        db_path=memory_cfg.db_path,
        retention_days=memory_cfg.retention_days,
        external_memory_use=memory_cfg.external_memory_use,
        owner_channel_refs=memory_cfg.owner_channel_refs,
        history_behavior=getattr(
            memory_cfg.history_behavior, "value", str(memory_cfg.history_behavior)
        ),
        archive_path=memory_cfg.archive_path,
        history_performance=memory_cfg.history_performance.model_copy(),
        background_llm_daily_token_budget=memory_cfg.background_llm_daily_token_budget,
        embedding=_build_memory_embedding_config(memory_cfg),
        reranker=_build_memory_reranker_config(memory_cfg),
        query_expansion=_build_query_expansion_config(memory_cfg),
        graph_spreading=GraphSpreadingConfigModel(enabled=memory_cfg.graph_spreading.enabled),
        entity_semantic_edges=EntitySemanticEdgeConfigModel(
            enabled=memory_cfg.entity_semantic_edges.enabled
        ),
        privacy_filter=PrivacyFilterConfigModel(
            enabled=memory_cfg.privacy_filter.enabled,
            default_action=memory_cfg.privacy_filter.default_action,
            blocked_domain_patterns=list(memory_cfg.privacy_filter.blocked_domain_patterns),
            blocked_path_patterns=list(memory_cfg.privacy_filter.blocked_path_patterns),
            redact_cloud_egress=memory_cfg.privacy_filter.redact_cloud_egress,
        ),
        l0=_build_memory_l0_config(memory_cfg),
        l1=_build_memory_l1_config(memory_cfg),
        l2=_build_memory_l2_config(memory_cfg),
        l3=_build_memory_l3_config(memory_cfg),
        l4=_build_memory_l4_config(memory_cfg),
    )


def _build_memory_embedding_config(memory_cfg: Any) -> EmbeddingConfigModel:
    return EmbeddingConfigModel(
        mode=getattr(memory_cfg.embedding.mode, "value", str(memory_cfg.embedding.mode)),
        local=EmbeddingLocalConfigModel(
            model_source=getattr(
                memory_cfg.embedding.local.model_source,
                "value",
                str(memory_cfg.embedding.local.model_source),
            ),
            managed_model_id=memory_cfg.embedding.local.managed_model_id,
            model_dir_path=memory_cfg.embedding.local.model_dir_path,
            idle_timeout_seconds=memory_cfg.embedding.local.idle_timeout_seconds,
            variant=memory_cfg.embedding.local.variant,
        ),
    )


def _build_memory_reranker_config(memory_cfg: Any) -> MemoryRerankerConfigModel:
    return MemoryRerankerConfigModel(
        top_k=memory_cfg.reranker.top_k,
        cross_encoder=CrossEncoderConfigModel(
            enabled=memory_cfg.reranker.cross_encoder.enabled,
            managed_model_id=memory_cfg.reranker.cross_encoder.managed_model_id,
        ),
    )


def _build_query_expansion_config(memory_cfg: Any) -> QueryExpansionConfigModel:
    return QueryExpansionConfigModel(
        enabled=memory_cfg.query_expansion.enabled,
        max_expansions=memory_cfg.query_expansion.max_expansions,
    )


def _build_memory_l0_config(memory_cfg: Any) -> MemoryL0ConfigModel:
    return MemoryL0ConfigModel(
        enabled=memory_cfg.l0.enabled,
        checkpoint_interval_seconds=memory_cfg.l0.checkpoint_interval_seconds,
        attention_update_turn_threshold=memory_cfg.l0.attention_update_turn_threshold,
        attention_update_idle_seconds=memory_cfg.l0.attention_update_idle_seconds,
        attention_update_max_delay_seconds=memory_cfg.l0.attention_update_max_delay_seconds,
    )


def _build_memory_l1_config(memory_cfg: Any) -> MemoryL1ConfigModel:
    return MemoryL1ConfigModel(
        enabled=memory_cfg.l1.enabled,
        retention_days=memory_cfg.l1.retention_days,
        vectors_enabled=memory_cfg.l1.vectors_enabled,
    )


def _build_memory_l2_config(memory_cfg: Any) -> MemoryL2ConfigModel:
    return MemoryL2ConfigModel(
        enabled=memory_cfg.l2.enabled,
        vectors_enabled=memory_cfg.l2.vectors_enabled,
        batch_flush_interval_seconds=memory_cfg.l2.batch_flush_interval_seconds,
        auto_extract_relations=memory_cfg.l2.auto_extract_relations,
        shadow_conflict_notification_enabled=memory_cfg.l2.shadow_conflict_notification_enabled,
        portrait_projection_refresh_delay_seconds=(
            memory_cfg.l2.portrait_projection_refresh_delay_seconds
        ),
    )


def _build_memory_l3_config(memory_cfg: Any) -> MemoryL3ConfigModel:
    return MemoryL3ConfigModel(
        enabled=memory_cfg.l3.enabled,
        retention_days=memory_cfg.l3.retention_days,
        vectors_enabled=memory_cfg.l3.vectors_enabled,
        llm_summary_enabled=memory_cfg.l3.llm_summary_enabled,
        hour_llm_summary_enabled=memory_cfg.l3.hour_llm_summary_enabled,
        temporal_llm_timeout_seconds=memory_cfg.l3.temporal_llm_timeout_seconds,
        temporal_llm_min_event_count=memory_cfg.l3.temporal_llm_min_event_count,
    )


def _build_memory_l4_config(memory_cfg: Any) -> MemoryL4ConfigModel:
    return MemoryL4ConfigModel(
        enabled=memory_cfg.l4.enabled,
        vectors_enabled=memory_cfg.l4.vectors_enabled,
        skill_extraction_enabled=memory_cfg.l4.skill_extraction_enabled,
        strategy_extraction_threshold=memory_cfg.l4.strategy_extraction_threshold,
        inactive_skill_retention_days=memory_cfg.l4.inactive_skill_retention_days,
        inactive_skill_min_attempts=memory_cfg.l4.inactive_skill_min_attempts,
    )


def load_full_personality() -> FullPersonalityConfigModel:
    """Load full personality config from the in-memory cache."""
    from ...personality.active_persona import get_current_personality_config
    from ...personality.communication import ConversationLanguage

    try:
        cached = get_current_personality_config()
        if cached is not None:
            return FullPersonalityConfigModel(**ConversationLanguage.configured().project(cached).to_dict())

        logger.warning("No personality config in cache, using default")
        return FullPersonalityConfigModel()
    except Exception as exc:
        logger.warning("Failed to load personality config, using default: %s", exc)
        return FullPersonalityConfigModel()


def build_llm_config_model(
    *,
    runtime_config: Any,
    raw_llm: Dict[str, Any],
    registry: LLMProviderRegistryModel,
) -> LLMConfigModel:
    providers: Dict[str, LLMProviderConfigModel] = {}
    for provider_id, provider in getattr(runtime_config.llm, "providers", {}).items():
        providers[provider_id] = _build_llm_provider_config(provider)

    selections: Dict[str, LLMSelectionConfigModel] = {}
    for selection_id, selection in getattr(runtime_config.llm, "selections", {}).items():
        selections[selection_id] = _build_llm_selection_config(
            runtime_config=runtime_config,
            registry=registry,
            selection_id=selection_id,
            selection=selection,
        )

    return LLMConfigModel(
        providers=providers,
        selections=selections,
        model_runtime_overrides=dict(
            getattr(runtime_config.llm, "model_runtime_overrides", {}) or {}
        ),
    )


def _build_llm_provider_config(
    provider: Any,
) -> LLMProviderConfigModel:
    return LLMProviderConfigModel(
        enabled=provider.enabled,
        provider_type=str(getattr(provider.provider_type, "value", provider.provider_type)),
        display_name=provider.display_name,
        provider_plan=getattr(provider, "provider_plan", None),
        api_key=getattr(provider, "api_key", None),
        base_url=getattr(provider, "base_url", None),
        services=_build_llm_provider_services_config(provider),
        api_format=provider.api_format,
        custom_models=list(getattr(provider, "custom_models", []) or []),
        custom_default_model=getattr(provider, "custom_default_model", None),
        model_metadata_overrides=dict(getattr(provider, "model_metadata_overrides", {}) or {}),
    )


def _build_llm_provider_services_config(
    provider: Any,
) -> LLMProviderServicesConfigModel:
    services = getattr(provider, "services", None)
    chat = getattr(services, "chat", None)
    embedding = getattr(services, "embedding", None)
    image_generation = getattr(services, "image_generation", None)
    tts = getattr(services, "tts", None)
    return LLMProviderServicesConfigModel(
        chat=_build_provider_connection_config(chat, default_enabled=True),
        embedding=_build_provider_connection_config(
            embedding,
            default_enabled=True,
        ),
        image_generation=_build_image_generation_connection_config(image_generation),
        asr=services.asr if services is not None else {},
        tts=_build_tts_connection_config(tts),
    )


def _build_provider_connection_config(
    service: Any,
    *,
    default_enabled: bool,
) -> LLMProviderConnectionConfigModel:
    return LLMProviderConnectionConfigModel(
        enabled=getattr(service, "enabled", default_enabled),
        api_key=getattr(service, "api_key", None),
        base_url=getattr(service, "base_url", None),
    )


def _build_image_generation_connection_config(
    image_generation: Any,
) -> LLMProviderImageGenerationConfigModel:
    return LLMProviderImageGenerationConfigModel(
        enabled=getattr(image_generation, "enabled", False),
        api_key=getattr(image_generation, "api_key", None),
        base_url=getattr(image_generation, "base_url", None),
        timeout=getattr(image_generation, "timeout", 180),
        native_protocol=getattr(image_generation, "native_protocol", None),
    )


def _build_tts_connection_config(
    tts: Any,
) -> LLMProviderTTSConfigModel:
    return LLMProviderTTSConfigModel(
        enabled=getattr(tts, "enabled", False),
        api_key=getattr(tts, "api_key", None),
        base_url=getattr(tts, "base_url", None),
        protocol=getattr(tts, "protocol", "openai"),
        timeout=getattr(tts, "timeout", 90),
    )


def _build_llm_selection_config(
    *,
    runtime_config: Any,
    registry: LLMProviderRegistryModel,
    selection_id: str,
    selection: Any,
) -> LLMSelectionConfigModel:
    provider_settings = runtime_config.llm.providers.get(selection.provider_id)
    provider_lookup_id = _provider_lookup_id_for_selection(selection, provider_settings)
    if selection_id == "embedding":
        return _build_embedding_selection_config(
            registry=registry,
            selection=selection,
            provider_settings=provider_settings,
            provider_lookup_id=provider_lookup_id,
        )
    return _build_chat_selection_config(
        registry=registry,
        selection=selection,
        provider_settings=provider_settings,
    )


def _provider_lookup_id_for_selection(selection: Any, provider_settings: Any) -> str:
    if provider_settings is None:
        return selection.provider_id
    return str(
        getattr(
            getattr(provider_settings, "provider_type", ""),
            "value",
            getattr(provider_settings, "provider_type", ""),
        )
        or selection.provider_id
    )


def _build_embedding_selection_config(
    *,
    registry: LLMProviderRegistryModel,
    selection: Any,
    provider_settings: Any,
    provider_lookup_id: str,
) -> LLMSelectionConfigModel:
    embedding_meta = find_embedding_model_meta(
        registry,
        provider_lookup_id,
        selection.model,
        (
            getattr(provider_settings, "provider_plan", None)
            if provider_settings is not None
            else None
        ),
    )
    capability_override_enabled = bool(selection.capability_override_enabled)
    capabilities, provider_options = _embedding_selection_capabilities_and_options(
        selection,
        embedding_meta,
        capability_override_enabled=capability_override_enabled,
    )
    return LLMSelectionConfigModel(
        provider_id=selection.provider_id,
        model=selection.model,
        embedding_dimension=resolve_embedding_dimension(
            embedding_meta,
            getattr(selection, "embedding_dimension", None),
        ),
        capability_override_enabled=capability_override_enabled,
        capabilities=capabilities,
        limits=(
            selection_limits_from_registry_limits(embedding_meta.limits)
            if embedding_meta is not None and not capability_override_enabled
            else selection.limits
        ),
        provider_options=provider_options,
    )


def _embedding_selection_capabilities_and_options(
    selection: Any,
    embedding_meta: Any,
    *,
    capability_override_enabled: bool,
) -> tuple[LLMCapabilitiesSettings, Dict[str, Any]]:
    if capability_override_enabled:
        return selection.capabilities, dict(selection.provider_options or {})
    capabilities = LLMCapabilitiesSettings(
        vision=False,
        image_output=False,
        tool_calling=False,
        reasoning=False,
        embedding=True,
    )
    provider_options = (
        dict(embedding_meta.provider_options_example)
        if embedding_meta is not None
        else dict(selection.provider_options or {})
    )
    return capabilities, provider_options


def _build_chat_selection_config(
    *,
    registry: LLMProviderRegistryModel,
    selection: Any,
    provider_settings: Any,
) -> LLMSelectionConfigModel:
    resolved = resolve_llm_profile(
        selection,
        registry,
        provider_settings=provider_settings,
    )
    return LLMSelectionConfigModel(
        provider_id=selection.provider_id,
        model=selection.model,
        embedding_dimension=getattr(selection, "embedding_dimension", None),
        capability_override_enabled=bool(selection.capability_override_enabled),
        capabilities=resolved.capabilities,
        limits=selection_limits_from_registry_limits(resolved.limits),
        provider_options=resolved.provider_options,
    )


__all__ = [
    "build_llm_config_model",
    "build_memory_config",
    "load_full_personality",
]


def _recipient_settings(config: AppConfig, chat_local: bool) -> PrivacyRecipientSettings:
    """Expose only location classifications, never provider URLs, credentials or samples."""
    def endpoint(address: str) -> RecipientBoundary:
        return "local_endpoint" if is_local_llm_endpoint(address) else "remote_or_unknown"

    def classify(scenario: LLMScenario) -> RecipientBoundary:
        selection = scenario_selection(config, scenario)
        provider = config.llm.providers.get(selection.provider_id) if selection else None
        if provider is None:
            return "remote_or_unknown"
        service = provider.services.embedding if scenario == LLMScenario.EMBEDDING else provider.services.chat
        if not provider.enabled or not service.enabled:
            return "off"
        return endpoint(effective_service_base_url(provider, service))

    mode = config.agent.memory.embedding.mode
    storage = config.agent.memory.vector_storage
    model: RecipientBoundary = "off"
    if mode == EmbeddingMode.LOCAL:
        model = "service"
    elif mode == EmbeddingMode.REMOTE:
        model = classify(LLMScenario.EMBEDDING)
    return PrivacyRecipientSettings(
        core="local_endpoint" if chat_local else "remote_or_unknown",
        auxiliary=classify(LLMScenario.AUXILIARY),
        memory_summarizer=classify(LLMScenario.MEMORY_SUMMARIZER),
        embedding=model,
        vector_storage="service" if storage.backend == "sqlite_vec" else endpoint(storage.chroma.host),
    )


def build_privacy_filter_preview(
    payload: PrivacyFilterTestRequest, *, rules: PrivacyFilterConfigModel, chat_llm_is_local: bool, config: AppConfig,
) -> PrivacyFilterTestResponse:
    """Evaluate the sample against the selected draft or saved privacy settings."""
    settings = PrivacyFilterSettings(
        enabled=rules.enabled,
        default_action=rules.default_action,
        blocked_domain_patterns=list(rules.blocked_domain_patterns),
        blocked_path_patterns=list(rules.blocked_path_patterns),
        redact_cloud_egress=rules.redact_cloud_egress,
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
            recipients=_recipient_settings(config, chat_llm_is_local),
            action=decision.action,
            matched_rule=decision.matched_rule,
            reason=decision.reason,
            evaluated_rules="draft" if payload.privacy_filter is not None else "saved",
            chat_llm_is_local=chat_llm_is_local,
            cloud_egress_outcome=cloud_egress_outcome,
            redacted_text=redacted_text,
            was_redacted=was_redacted,
        ),
    )
