"""Pydantic schemas for the system configuration API."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from magi_plugin_sdk.runtime_paths import get_magi_home
from magi_plugin_sdk.endpoints import EndpointRef
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ...config.constants import DEFAULT_ALLOW_MEDIA_GROUNDING
from ...i18n import CommunicationLanguage
from ...config.memory_models import (
    DEFAULT_PRIVACY_BLOCKED_DOMAIN_PATTERNS,
    DEFAULT_PRIVACY_BLOCKED_PATH_PATTERNS,
    HistoryPerformanceSettings,
    MemoryL4LearningSettings,
    ExternalMemoryUse,
    OwnerChannelRef,
)
from ...config.models import (
    LLMCapabilitiesSettings,
    LLMConcurrencyOverrideSettings,
    LLMModelMetadataOverrideSettings,
    LLMSelectionLimitsSettings,
)
from ...system_suggestions.contracts import DismissalRecord
from ...utils.log_redaction import refresh_known_log_secrets
from .personality_config_schemas import PersonalityConfigModel as FullPersonalityConfigModel


from ...config.speech import SpeechSettings
from ...config.models import LLMProviderASRSettings


class AgentConfigModel(BaseModel):
    name: str = Field(default="magi-agent")
    description: Optional[str] = Field(default="Magi AI Agent Framework")


class LLMProviderConnectionConfigModel(BaseModel):
    enabled: bool = Field(default=True)
    api_key: Optional[str] = Field(default=None)
    base_url: Optional[str] = Field(default=None)


class LLMProviderImageGenerationConfigModel(LLMProviderConnectionConfigModel):
    enabled: bool = Field(default=False)
    timeout: int = Field(default=180, ge=1)
    native_protocol: Optional[str] = Field(default=None)


class LLMProviderTTSConfigModel(LLMProviderConnectionConfigModel):
    enabled: bool = Field(default=False)
    protocol: Literal["openai", "minimax", "dashscope"] = "openai"
    timeout: int = Field(default=90, ge=1, le=180)


class LLMProviderServicesConfigModel(BaseModel):
    chat: LLMProviderConnectionConfigModel = Field(default_factory=LLMProviderConnectionConfigModel)
    embedding: LLMProviderConnectionConfigModel = Field(
        default_factory=LLMProviderConnectionConfigModel
    )
    image_generation: LLMProviderImageGenerationConfigModel = Field(
        default_factory=LLMProviderImageGenerationConfigModel
    )
    asr: LLMProviderASRSettings = Field(default_factory=LLMProviderASRSettings)
    tts: LLMProviderTTSConfigModel = Field(default_factory=LLMProviderTTSConfigModel)


class LLMProviderConfigModel(BaseModel):
    enabled: bool = Field(default=True)
    provider_type: str = Field(default="openai")
    display_name: str = Field(default="OpenAI")
    provider_plan: Optional[str] = Field(default=None)
    api_key: Optional[str] = Field(default=None)
    base_url: Optional[str] = Field(default=None)
    services: LLMProviderServicesConfigModel = Field(default_factory=LLMProviderServicesConfigModel)
    api_format: Optional[str] = Field(default=None)
    custom_models: List[str] = Field(default_factory=list)
    custom_default_model: Optional[str] = Field(default=None)
    model_metadata_overrides: Dict[str, LLMModelMetadataOverrideSettings] = Field(
        default_factory=dict
    )


class LLMSelectionConfigModel(BaseModel):
    provider_id: str = Field(default="")
    model: str = Field(default="")
    embedding_dimension: Optional[int] = Field(default=None, ge=1)
    capability_override_enabled: bool = Field(default=False)
    capabilities: LLMCapabilitiesSettings = Field(default_factory=LLMCapabilitiesSettings)
    limits: LLMSelectionLimitsSettings = Field(default_factory=LLMSelectionLimitsSettings)
    provider_options: Dict[str, Any] = Field(default_factory=dict)


class LLMConfigModel(BaseModel):
    providers: Dict[str, LLMProviderConfigModel] = Field(default_factory=dict)
    selections: Dict[str, LLMSelectionConfigModel] = Field(
        default_factory=lambda: {
            "auxiliary": LLMSelectionConfigModel(),
            "core": LLMSelectionConfigModel(),
            "memory_summarizer": LLMSelectionConfigModel(),
            "embedding": LLMSelectionConfigModel(
                capabilities=LLMCapabilitiesSettings(
                    vision=False,
                    image_output=False,
                    tool_calling=False,
                    reasoning=False,
                    embedding=True,
                ),
            ),
            "image_generation": LLMSelectionConfigModel(
                capabilities=LLMCapabilitiesSettings(
                    vision=False,
                    image_output=True,
                    tool_calling=False,
                    reasoning=False,
                    embedding=False,
                ),
            ),
        }
    )
    model_runtime_overrides: Dict[str, LLMConcurrencyOverrideSettings] = Field(default_factory=dict)


class MemoryL0ConfigModel(BaseModel):
    enabled: bool = Field(default=True)
    checkpoint_interval_seconds: int = Field(default=30, ge=1)
    attention_update_turn_threshold: int = Field(default=3, ge=1, le=20)
    attention_update_idle_seconds: int = Field(default=30, ge=1, le=300)
    attention_update_max_delay_seconds: int = Field(default=90, ge=1, le=600)

    @model_validator(mode="after")
    def validate_attention_update_delays(self) -> "MemoryL0ConfigModel":
        """Keep the hard update deadline at or beyond the idle deadline."""
        if self.attention_update_max_delay_seconds < self.attention_update_idle_seconds:
            raise ValueError(
                "attention_update_max_delay_seconds must be greater than or equal to "
                "attention_update_idle_seconds"
            )
        return self


class MemoryL1ConfigModel(BaseModel):
    enabled: bool = Field(default=True)
    retention_days: int = Field(default=90, ge=1)
    vectors_enabled: bool = Field(default=True)


class MemoryL2ConfigModel(BaseModel):
    enabled: bool = Field(default=True)
    vectors_enabled: bool = Field(default=True)
    batch_flush_interval_seconds: int = Field(default=60, ge=30)
    auto_extract_relations: bool = Field(default=True)
    shadow_conflict_notification_enabled: bool = Field(default=True)
    portrait_projection_refresh_delay_seconds: float = Field(default=120.0, ge=0.0)


class MemoryL3ConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(default=True)
    retention_days: int = Field(default=365, ge=1)
    vectors_enabled: bool = Field(default=True)
    llm_summary_enabled: bool = Field(default=True)
    hour_llm_summary_enabled: bool = Field(default=False)
    temporal_llm_timeout_seconds: Optional[float] = Field(default=None, ge=0.1)
    temporal_llm_min_event_count: int = Field(default=2, ge=1)


class MemoryL4ConfigModel(MemoryL4LearningSettings):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(default=True)
    vectors_enabled: bool = Field(default=True)
    inactive_skill_retention_days: int = Field(default=30, ge=1)
    inactive_skill_min_attempts: int = Field(default=5, ge=1)


class CrossEncoderConfigModel(BaseModel):
    enabled: bool = Field(default=False)
    managed_model_id: Optional[str] = Field(default=None)


class MemoryRerankerConfigModel(BaseModel):
    top_k: int = Field(default=8, ge=1)
    cross_encoder: CrossEncoderConfigModel = Field(default_factory=CrossEncoderConfigModel)


class EmbeddingLocalConfigModel(BaseModel):
    model_source: str = Field(default="managed")
    managed_model_id: Optional[str] = Field(default=None)
    model_dir_path: Optional[str] = Field(default=None)
    idle_timeout_seconds: int = Field(default=1800, ge=60)
    variant: Optional[str] = Field(default=None)


class EmbeddingConfigModel(BaseModel):
    mode: str = Field(default="remote")
    local: EmbeddingLocalConfigModel = Field(default_factory=EmbeddingLocalConfigModel)


class QueryExpansionConfigModel(BaseModel):
    enabled: bool = Field(default=True)
    max_expansions: int = Field(default=2, ge=1, le=5)


class GraphSpreadingConfigModel(BaseModel):
    enabled: bool = Field(default=True)


class EntitySemanticEdgeConfigModel(BaseModel):
    enabled: bool = Field(default=False)


class PrivacyFilterConfigModel(BaseModel):
    enabled: bool = Field(default=True)
    default_action: Literal["local_only", "drop"] = Field(default="local_only")
    blocked_domain_patterns: List[str] = Field(
        default_factory=lambda: list(DEFAULT_PRIVACY_BLOCKED_DOMAIN_PATTERNS)
    )
    blocked_path_patterns: List[str] = Field(
        default_factory=lambda: list(DEFAULT_PRIVACY_BLOCKED_PATH_PATTERNS)
    )
    redact_cloud_egress: bool = Field(default=True)


class MemoryConfigModel(BaseModel):
    db_path: Optional[str] = Field(default_factory=lambda: str(get_magi_home() / "data/memory"))
    retention_days: int = Field(default=90, ge=1)
    external_memory_use: ExternalMemoryUse = "query_only"
    owner_channel_refs: list[OwnerChannelRef] = Field(default_factory=list, max_length=64)
    history_behavior: str = Field(default="archive")
    history_performance: HistoryPerformanceSettings = Field(default_factory=HistoryPerformanceSettings)
    archive_path: Optional[str] = Field(default_factory=lambda: str(get_magi_home() / "data/memory/archive"))
    background_llm_daily_token_budget: int = Field(default=0, ge=0)
    embedding: EmbeddingConfigModel = Field(default_factory=EmbeddingConfigModel)
    reranker: MemoryRerankerConfigModel = Field(default_factory=MemoryRerankerConfigModel)
    query_expansion: QueryExpansionConfigModel = Field(default_factory=QueryExpansionConfigModel)
    graph_spreading: GraphSpreadingConfigModel = Field(default_factory=GraphSpreadingConfigModel)
    entity_semantic_edges: EntitySemanticEdgeConfigModel = Field(
        default_factory=EntitySemanticEdgeConfigModel
    )
    privacy_filter: PrivacyFilterConfigModel = Field(default_factory=PrivacyFilterConfigModel)
    l0: MemoryL0ConfigModel = Field(default_factory=MemoryL0ConfigModel)
    l1: MemoryL1ConfigModel = Field(default_factory=MemoryL1ConfigModel)
    l2: MemoryL2ConfigModel = Field(default_factory=MemoryL2ConfigModel)
    l3: MemoryL3ConfigModel = Field(default_factory=MemoryL3ConfigModel)
    l4: MemoryL4ConfigModel = Field(default_factory=MemoryL4ConfigModel)


class UserPreferencesModel(BaseModel):
    # Destination preferences have their own validated mutation API.
    delivery_targets: list[EndpointRef] = Field(default_factory=list, max_length=32)
    onboarding_completed: bool = Field(default=False)
    first_conversation_completed: bool = Field(
        default=False,
        description=(
            "Legacy onboarding state retained for existing saved preferences. "
            "The chat UI no longer uses it to show starter prompts."
        ),
    )
    suggestion_dismissals: dict[str, DismissalRecord] = Field(
        default_factory=dict,
        description=(
            "Map of dedupe_key → DismissalRecord. The signal matcher filters "
            "out any candidate whose dedupe_key appears here and whose TTL "
            "(based on kind) has not yet expired."
        ),
    )
    developer_mode: bool = Field(
        default=False,
        description="Enable developer and operator views across navigation and settings.",
    )
    scenario: Optional[str] = Field(default=None)
    language: str = Field(default="zh")
    communication_language: CommunicationLanguage = Field(default="auto")
    default_chat_workspace_path: Optional[str] = Field(default_factory=lambda: str(get_magi_home() / "chat-workspace"))
    streaming_chat_enabled: bool = Field(default=False)
    conversation_rhythm_enabled: bool = Field(default=True)
    allow_media_grounding_for_conversation: bool = Field(default=DEFAULT_ALLOW_MEDIA_GROUNDING)
    allow_interjection: bool = Field(default=False)
    allow_ask_in_background: bool = Field(default=False)
    ambient_ip_location_enabled: bool = Field(default=False)
    manual_entry_weather_enrichment_enabled: bool = Field(default=False)


class LanguagePreferenceUpdateRequest(BaseModel):
    language: Literal["zh", "en"] = Field(description="Preferred application language.")


class OnboardingRevisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _register_secrets_before_validation(cls, value: Any) -> Any:
        refresh_known_log_secrets(value)
        return value


class OnboardingConfigUpdateRequest(OnboardingRevisionRequest):
    language: Literal["zh", "en"] = Field(description="Center default language.")
    communication_language: CommunicationLanguage | None = Field(
        default=None, description="Conversation preference. Omit to keep the current choice.",
    )
    llm: LLMConfigModel = Field(description="LLM configuration selected during onboarding.")


class NetworkProxyConfigModel(BaseModel):
    enabled: bool = Field(default=False)
    proxy_type: str = Field(default="http")
    host: str = Field(default="127.0.0.1")
    port: int = Field(default=7890, ge=1, le=65535)
    username: str = Field(default="")
    password: str = Field(default="")


class DiagnosticsConfigModel(BaseModel):
    full_content_logging_enabled: bool = Field(default=False)


class PersonalitySettingsModel(BaseModel):
    state_memory_enabled: bool = Field(default=True)
    state_transition_enabled: bool = Field(default=True)
    background_reflection_enabled: bool = Field(default=False)
    proactive_sharing_enabled: bool = Field(default=False)
    reflection_daily_limit: int = Field(default=2, ge=1, le=12)

    def normalized(self) -> "PersonalitySettingsModel":
        """Normalize runtime personality settings."""
        return self


class TimelineSourceConfigModel(BaseModel):
    enabled: bool = Field(default=True)
    sync_mode: str = Field(default="interval")
    sync_interval_minutes: int = Field(default=15, ge=1)
    default_retention_mode: str = Field(default="analyze_only")
    storage_mode: str = Field(default="managed")
    source_path: Optional[str] = Field(default=None)
    fetch_page_content: bool = Field(default=False)
    edge_whitelist: List[str] = Field(default_factory=list)


class TimelineSourcesConfigModel(BaseModel):
    photo_library: TimelineSourceConfigModel = Field(
        default_factory=lambda: TimelineSourceConfigModel(
            enabled=False,
            sync_mode="manual",
            sync_interval_minutes=60,
            default_retention_mode="analyze_only",
            storage_mode="external_reference",
            edge_whitelist=["CAPTURED", "RELATED_TO", "INTERACTED_WITH", "CREATED"],
        )
    )
    calendar: Optional[TimelineSourceConfigModel] = Field(default=None)
    chrome_history: Optional[TimelineSourceConfigModel] = Field(default=None)
    git_activity: Optional[TimelineSourceConfigModel] = Field(default=None)
    screen_time: Optional[TimelineSourceConfigModel] = Field(default=None)
    terminal_history: Optional[TimelineSourceConfigModel] = Field(default=None)
    netease_music: Optional[TimelineSourceConfigModel] = Field(default=None)


class TimelineConfigModel(BaseModel):
    sources: TimelineSourcesConfigModel = Field(default_factory=TimelineSourcesConfigModel)


class SystemConfigModel(BaseModel):
    speech: SpeechSettings = Field(default_factory=SpeechSettings)
    revision: Optional[str] = Field(default=None, description="Snapshot revision required for general configuration writes.")
    agent: AgentConfigModel = Field(default_factory=AgentConfigModel)
    llm: LLMConfigModel = Field(default_factory=LLMConfigModel)
    memory: MemoryConfigModel = Field(default_factory=MemoryConfigModel)
    preferences: UserPreferencesModel = Field(default_factory=UserPreferencesModel)
    network: NetworkProxyConfigModel = Field(default_factory=NetworkProxyConfigModel)
    diagnostics: DiagnosticsConfigModel = Field(default_factory=DiagnosticsConfigModel)
    personality: FullPersonalityConfigModel = Field(default_factory=FullPersonalityConfigModel)
    personalitySettings: PersonalitySettingsModel = Field(default_factory=PersonalitySettingsModel)
    skills: List[str] = Field(default_factory=list)
    timeline: TimelineConfigModel = Field(default_factory=TimelineConfigModel)

    @model_validator(mode="before")
    @classmethod
    def _register_secrets_before_validation(cls, value: Any) -> Any:
        refresh_known_log_secrets(value)
        return value


class ConfigResponse(BaseModel):
    success: bool
    message: str
    data: Optional[SystemConfigModel] = None


class OnboardingTemplateDataModel(BaseModel):
    config: SystemConfigModel


class OnboardingTemplateResponse(BaseModel):
    success: bool
    message: str
    data: Optional[OnboardingTemplateDataModel] = None


class OnboardingStatusDataModel(BaseModel):
    completed: bool


class OnboardingStatusResponse(BaseModel):
    success: bool
    message: str
    data: OnboardingStatusDataModel


class TestTelegramConnectionRequest(BaseModel):
    bot_token: str
    proxy: str = ""

    @model_validator(mode="before")
    @classmethod
    def _register_secrets_before_validation(cls, value: Any) -> Any:
        refresh_known_log_secrets(value)
        return value


class TestTelegramConnectionResponse(BaseModel):
    success: bool
    message: str
    bot_username: str = ""
    bot_id: int = 0


class SecretStorageStatusModel(BaseModel):
    backend: str
    secure: bool
    detail: str


class SecurityStatusDataModel(BaseModel):
    secret_storage: SecretStorageStatusModel
    privacy_filter_enabled: bool
    default_action: Literal["local_only", "drop"]
    redact_cloud_egress: bool
    blocked_domain_count: int
    blocked_path_count: int
    default_blocked_domain_patterns: List[str] = Field(
        default_factory=lambda: list(DEFAULT_PRIVACY_BLOCKED_DOMAIN_PATTERNS)
    )
    default_blocked_path_patterns: List[str] = Field(
        default_factory=lambda: list(DEFAULT_PRIVACY_BLOCKED_PATH_PATTERNS)
    )


class SecurityStatusResponse(BaseModel):
    success: bool
    message: str
    data: SecurityStatusDataModel


class PrivacyFilterTestRequest(BaseModel):
    sample_text: str = Field(default="")
    url: str = Field(default="")
    path: str = Field(default="")
    privacy_filter: Optional[PrivacyFilterConfigModel] = Field(default=None)


RecipientBoundary = Literal["service", "local_endpoint", "remote_or_unknown", "off"]


class PrivacyRecipientSettings(BaseModel):
    core: RecipientBoundary
    auxiliary: RecipientBoundary
    memory_summarizer: RecipientBoundary
    embedding: RecipientBoundary
    vector_storage: RecipientBoundary


class PrivacyFilterTestDataModel(BaseModel):
    recipients: PrivacyRecipientSettings
    action: Literal["allow", "local_only", "drop"]
    matched_rule: Optional[str] = None
    reason: Optional[str] = None
    evaluated_rules: Literal["draft", "saved"] = "saved"
    chat_llm_is_local: bool = False
    cloud_egress_outcome: Literal[
        "not_ingested",
        "blocked_local_only",
        "local_chat_model",
        "sent_redacted",
        "sent_unchanged",
    ] = "sent_unchanged"
    redacted_text: str = ""
    was_redacted: bool = False


class PrivacyFilterTestResponse(BaseModel):
    success: bool
    message: str
    data: PrivacyFilterTestDataModel
