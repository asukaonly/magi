import { z } from 'zod';
import { getRuntimeGeneration } from '@/runtime/config';
import { seedSystemConfigCache } from '@/runtime/config-read-cache';
import { withoutDevicePreferences, type DevicePreferences } from '@/runtime/device-preferences';
import { api, unwrapGatewayPayload } from '../client';
import type { components } from '../generated/config-types';
import {
  ApiContractError,
  parseConfigResponse,
  parseOnboardingStatusResponse,
  parseOnboardingTemplateResponse,
  parsePrivacyFilterTestResponse,
  parseSecurityStatusResponse,
} from '../config-contract';
import { DEFAULT_PERSONALITY_CONFIG, type PersonalityConfig } from './personas';

export type PersonalitySettingsConfig = components['schemas']['PersonalitySettingsModel'];

export const DEFAULT_PERSONALITY_SETTINGS_CONFIG: PersonalitySettingsConfig = {
  state_memory_enabled: true,
  state_transition_enabled: true,
  background_reflection_enabled: false,
  proactive_sharing_enabled: false,
  reflection_daily_limit: 2,
};

export type LanguageCode = 'zh' | 'en';
export type CommunicationLanguage = components['schemas']['UserPreferencesModel']['communication_language'];
export type LLMProvider =
  | 'openai'
  | 'anthropic'
  | 'glm'
  | 'gemini'
  | 'grok'
  | 'deepseek'
  | 'dashscope'
  | 'kimi'
  | 'minimax'
  | 'xiaomimimo'
  | 'custom'
  | 'local';
export type ApiFormat = 'openai' | 'anthropic';
export type LLMScenario = 'auxiliary' | 'core' | 'memory_summarizer' | 'embedding' | 'image_generation';

export interface UserPreferences extends DevicePreferences {
  onboarding_completed: boolean;
  first_conversation_completed: boolean;
  developer_mode: boolean;
  scenario?: string | null;
  language: LanguageCode;
  communication_language: CommunicationLanguage;
  default_chat_workspace_path: string | null;
  streaming_chat_enabled: boolean;
  conversation_rhythm_enabled: boolean;
  allow_media_grounding_for_conversation: boolean;
  allow_interjection: boolean;
  allow_ask_in_background: boolean;
  ambient_ip_location_enabled: boolean;
  manual_entry_weather_enrichment_enabled: boolean;
}

export interface AgentConfig {
  name: string;
  description?: string;
}

export type ProxyType = 'http' | 'socks5';

export interface NetworkProxyConfig {
  enabled: boolean;
  proxy_type: ProxyType;
  host: string;
  port: number;
  username: string;
  password: string;
}

export type DiagnosticsConfig = components['schemas']['DiagnosticsConfigModel'];

export interface LLMProviderConfig {
  enabled: boolean;
  provider_type: LLMProvider;
  display_name: string;
  provider_plan?: string | null;
  api_key?: string;
  base_url?: string;
  services: LLMProviderServicesConfig;
  api_format?: ApiFormat;
  custom_models?: string[];
  custom_default_model?: string;
  model_metadata_overrides?: Record<string, LLMModelMetadataOverride>;
}

export interface LLMProviderConnectionConfig {
  enabled: boolean;
  api_key?: string;
  base_url?: string;
}

export interface LLMProviderImageGenerationConfig extends LLMProviderConnectionConfig {
  timeout?: number;
  native_protocol?: string | null;
}

export interface LLMProviderTTSConfig extends LLMProviderConnectionConfig {
  protocol?: 'openai' | 'openai_compatible' | 'minimax' | 'dashscope';
  timeout?: number;
}

export interface LLMProviderASRConfig extends LLMProviderConnectionConfig {
  model: string | null;
  timeout: number;
}

export interface LLMProviderServicesConfig {
  asr: LLMProviderASRConfig;
  chat: LLMProviderConnectionConfig;
  embedding: LLMProviderConnectionConfig;
  image_generation: LLMProviderImageGenerationConfig;
  tts: LLMProviderTTSConfig;
}

export interface LLMSelectionConfig {
  provider_id: string;
  model: string;
  embedding_dimension?: number | null;
  capability_override_enabled: boolean;
  capabilities: LLMCapabilities;
  limits: LLMLimits;
  provider_options: Record<string, unknown>;
}

export type ReasoningOptions = components['schemas']['ReasoningOptions'];
export type ReasoningEffort = components['schemas']['ReasoningEffort'];

export interface LLMConfig {
  readonly core_reasoning?: ReasoningOptions | null;
  providers: Record<string, LLMProviderConfig>;
  selections: Record<LLMScenario, LLMSelectionConfig>
    & Partial<Record<'context_compact' | 'timeline_diary_narrative', LLMSelectionConfig>>;
  model_runtime_overrides: Record<string, LLMConcurrencyOverrideConfig>;
}

export type LLMCapabilities = components['schemas']['LLMCapabilitiesSettings'];

export interface LLMLimits {
  context_window?: number | null;
  max_output_tokens?: number | null;
  max_tool_schemas?: number | null;
  max_schema_tokens?: number | null;
}

export interface LLMCapabilityOverrides {
  vision?: boolean | null;
  image_output?: boolean | null;
  tool_calling?: boolean | null;
  reasoning?: boolean | null;
  embedding?: boolean | null;
}

export interface LLMLimitsOverride {
  context_window?: number | null;
  max_output_tokens?: number | null;
  max_tool_schemas?: number | null;
  max_schema_tokens?: number | null;
}

export type LLMModelCost = Partial<components['schemas']['LLMModelCostModel']> & { currency: string };

export type ModelVendor = components['schemas']['ModelVendor'];

export interface LLMModelMetadataOverride {
  label?: string | null;
  description?: string | null;
  icon?: string | null;
  vendor?: ModelVendor | null;
  capabilities?: LLMCapabilityOverrides;
  limits?: LLMLimitsOverride;
  input_modalities?: string[] | null;
  output_modalities?: string[] | null;
  provider_options_example?: Record<string, unknown> | null;
  cost?: LLMModelCost | null;
  hidden?: boolean | null;
  preferred?: boolean | null;
  source_note?: string | null;
  dimensions?: number[] | null;
}

export interface LLMConcurrencyOverrideConfig {
  max_concurrency?: number | null;
}

export interface LLMProviderFieldConfig {
  visible: boolean;
  required: boolean;
  placeholder?: string;
  options?: string[];
}

export interface LLMChatModelNotice {
  models: string[];
  hosts: string[];
  provider_plan: string | null;
  kind: 'retirement' | 'redirect' | 'existing_projects' | 'retention';
  replacement: string;
  shutdown_date: string | null;
}

export interface LLMProviderMeta {
  id: string;
  chat_model_notices?: LLMChatModelNotice[];
  provider_type?: LLMProvider | string;
  source?: 'builtin' | 'custom';
  display_name?: string;
  description?: string;
  icon?: string;
  default_model?: string;
  default_classify_model?: string;
  default_base_url?: string;
  provider_plan?: string | null;
  plans?: LLMProviderPlanMeta[];
  api_format?: ApiFormat;
  chat_models?: LLMChatModelMeta[];
  embedding_models?: LLMEmbeddingModelMeta[];
  image_generation_models?: LLMGenerationModelMeta[];
  audio_generation_models?: LLMGenerationModelMeta[];
  fields?: Record<string, LLMProviderFieldConfig>;
  resolved_chat_models?: LLMResolvedChatModelMeta[];
  resolved_embedding_models?: LLMResolvedEmbeddingModelMeta[];
  resolved_image_generation_models?: LLMResolvedImageGenerationModelMeta[];
}

export interface LLMProviderPlanMeta {
  id: string;
  display_name?: string | null;
  description?: string | null;
  icon?: string | null;
  default_model?: string | null;
  default_classify_model?: string | null;
  default_base_url?: string | null;
  allowed_scenarios?: string[] | null;
  endpoints?: LLMProviderPlanEndpointMeta[];
  chat_models?: LLMChatModelMeta[] | null;
  embedding_models?: LLMEmbeddingModelMeta[] | null;
  image_generation_models?: LLMGenerationModelMeta[] | null;
  audio_generation_models?: LLMGenerationModelMeta[] | null;
  fields?: Record<string, LLMProviderFieldConfig> | null;
}

export interface LLMProviderPlanEndpointMeta {
  id: string;
  label: string;
  country?: string | null;
  base_url: string;
  api_format?: ApiFormat | string | null;
}

export interface LLMCustomProviderMeta {
  enabled: boolean;
  display_name?: string;
  description?: string;
  icon?: string;
  fields?: Record<string, LLMProviderFieldConfig>;
  capabilities?: LLMCapabilities;
  limits?: LLMLimits;
  provider_options_example?: Record<string, unknown>;
}

export interface LLMChatCapabilities {
  vision: boolean;
  image_output: boolean;
  tool_calling: boolean;
  reasoning: boolean;
}

export interface LLMChatModelMeta {
  id: string;
  label?: string;
  vendor?: ModelVendor;
  capabilities: LLMChatCapabilities;
  limits: LLMLimits;
  cost?: LLMModelCost | null;
  provider_options_example?: Record<string, unknown>;
}

export type LLMResolvedModelSource = 'builtin' | 'manual';

export interface LLMResolvedChatModelMeta extends LLMChatModelMeta {
  description?: string;
  icon?: string;
  source: LLMResolvedModelSource;
  hidden: boolean;
  preferred: boolean;
  input_modalities: string[];
  output_modalities: string[];
}

export interface LLMResolvedImageGenerationModelMeta {
  id: string;
  label?: string;
  description?: string;
  icon?: string;
  source: LLMResolvedModelSource;
  hidden: boolean;
  preferred: boolean;
  capabilities: LLMCapabilities;
  limits: LLMLimits;
  input_modalities: string[];
  output_modalities: string[];
  provider_options_example?: Record<string, unknown>;
  cost?: LLMModelCost | null;
  supported_sizes?: string[];
  supported_qualities?: string[];
  supports_seed?: boolean;
  supports_negative_prompt?: boolean;
  supports_reference?: boolean;
  max_n?: number;
  native_protocol?: string;
}

export interface LLMEmbeddingModelMeta {
  id: string;
  label?: string;
  dimensions: number[];
  limits?: LLMLimits;
  cost?: LLMModelCost | null;
  provider_options_example?: Record<string, unknown>;
}

export interface LLMResolvedEmbeddingModelMeta extends LLMEmbeddingModelMeta {
  description?: string;
  icon?: string;
  source: LLMResolvedModelSource;
  hidden: boolean;
  preferred: boolean;
  capabilities: LLMCapabilities;
  input_modalities: string[];
  output_modalities: string[];
}

export interface LLMGenerationModelMeta {
  id: string;
  label?: string;
  cost?: LLMModelCost | null;
  provider_options_example?: Record<string, unknown>;
  supported_sizes?: string[];
  supported_qualities?: string[];
  supports_seed?: boolean;
  supports_negative_prompt?: boolean;
  supports_reference?: boolean;
  max_n?: number;
  native_protocol?: string;
}

export interface LLMProviderRegistry {
  templates: LLMProviderMeta[];
  providers: LLMProviderMeta[];
  custom_provider: LLMCustomProviderMeta;
  plugin_providers?: PluginModelProviderCatalogEntry[];
}

export interface PluginModelProviderCatalogEntry {
  provider_id: string;
  plugin_id: string;
  connection_id: string;
  display_name: string;
  model_selection: 'manual';
}

export interface LLMProviderCatalog {
  shadowed_templates: Record<string, LLMProviderMeta>;
  providers: LLMProviderMeta[];
  plugin_providers?: PluginModelProviderCatalogEntry[];
}

export interface LLMProviderCatalogResolveRequest {
  providers: Record<string, LLMProviderConfig>;
}

export interface LLMCustomProviderTemplateData {
  template: LLMCustomProviderMeta;
  defaults: LLMProviderConfig;
}

export interface OnboardingTemplateData {
  config: SystemConfig;
}

export interface DiscoverLLMProviderModelsRequest {
  provider_id: string;
  provider: LLMProviderConfig;
  service: 'chat' | 'embedding';
}

const discoveredModels = z.object({
  models: z.array(z.string().trim().min(1)),
  default_model: z.string().nullish(),
});
export type DiscoverLLMProviderModelsResponse = z.infer<typeof discoveredModels>;

export interface TestLLMProviderConnectionRequest {
  provider_id: string;
  provider: LLMProviderConfig;
  model: string;
}

export interface TestLLMProviderConnectionResponse {
  model: string;
  latency_ms: number;
  preview: string;
}

// Re-export PersonalityConfig from personality module
export type { PersonalityConfig };

export type MemoryL0Config = components['schemas']['MemoryL0ConfigModel'];
export type MemoryL1Config = components['schemas']['MemoryL1ConfigModel'];
export type MemoryL2Config = components['schemas']['MemoryL2ConfigModel'];
export type MemoryL3Config = components['schemas']['MemoryL3ConfigModel'];
export type MemoryL4Config = components['schemas']['MemoryL4ConfigModel'];

export type CrossEncoderConfig = components['schemas']['CrossEncoderConfigModel'];

export type MemoryRerankerConfig = components['schemas']['MemoryRerankerConfigModel'];

export type QueryExpansionConfig = components['schemas']['QueryExpansionConfigModel'];

export type GraphSpreadingConfig = components['schemas']['GraphSpreadingConfigModel'];

export type EmbeddingMode = 'off' | 'remote' | 'local';
export type LocalEmbeddingModelSource = 'managed' | 'external';

export interface LocalEmbeddingConfig {
  model_source: LocalEmbeddingModelSource;
  managed_model_id: string | null;
  model_dir_path: string | null;
  idle_timeout_seconds: number;
  variant: string | null;
}

export interface EmbeddingConfig {
  mode: EmbeddingMode;
  local: LocalEmbeddingConfig;
}

export interface PrivacyFilterConfig {
  enabled: boolean;
  default_action: 'local_only' | 'drop';
  blocked_domain_patterns: string[];
  blocked_path_patterns: string[];
  redact_cloud_egress: boolean;
}

export type SecretStorageStatus = components['schemas']['SecretStorageStatusModel'];
export type SecurityStatusData = components['schemas']['SecurityStatusDataModel'];

export interface PrivacyFilterTestRequest {
  sample_text?: string;
  url?: string;
  path?: string;
  privacy_filter?: PrivacyFilterConfig;
}

export type PrivacyFilterTestResult = components['schemas']['PrivacyFilterTestDataModel'];

export interface MemoryConfig extends Pick<components['schemas']['MemoryConfigModel'],
  'external_memory_use' | 'owner_channel_refs' | 'history_performance' | 'retention_days' | 'entity_semantic_edges'> {
  db_path?: string;
  history_behavior: 'delete' | 'archive';
  archive_path?: string | null;
  background_llm_daily_token_budget?: number;
  embedding: EmbeddingConfig;
  reranker: MemoryRerankerConfig;
  query_expansion: QueryExpansionConfig;
  graph_spreading: GraphSpreadingConfig;
  privacy_filter?: PrivacyFilterConfig;
  l0: MemoryL0Config;
  l1: MemoryL1Config;
  l2: MemoryL2Config;
  l3: MemoryL3Config;
  l4: MemoryL4Config;
}

export type TimelineSyncMode = 'manual' | 'interval' | 'watch';
export type TimelineRetentionMode = 'retain_raw' | 'analyze_only';
export type TimelineStorageMode = 'managed' | 'external_reference';

export interface TimelineSourceConfig {
  enabled: boolean;
  sync_mode: TimelineSyncMode;
  sync_interval_minutes: number;
  default_retention_mode: TimelineRetentionMode;
  storage_mode: TimelineStorageMode;
  source_path?: string | null;
  fetch_page_content: boolean;
  edge_whitelist: string[];
}

export interface TimelineConfig {
  sources: {
    photo_library: TimelineSourceConfig;
    calendar?: TimelineSourceConfig;
    chrome_history?: TimelineSourceConfig;
    git_activity?: TimelineSourceConfig;
    screen_time?: TimelineSourceConfig;
    terminal_history?: TimelineSourceConfig;
    netease_music?: TimelineSourceConfig;
    [key: string]: TimelineSourceConfig | undefined;
  };
}

export interface SystemConfig {
  speech: components['schemas']['SpeechSettings'];
  revision?: string | null;
  agent: AgentConfig;
  llm: LLMConfig;
  memory: MemoryConfig;
  preferences: UserPreferences;
  network: NetworkProxyConfig;
  diagnostics: DiagnosticsConfig;
  personality: PersonalityConfig;
  personalitySettings: PersonalitySettingsConfig;
  skills: string[];
  timeline: TimelineConfig;
}

export type VectorLayerId = 'l1' | 'l2_entities' | 'l2_edges' | 'l3' | 'l4';
export type EmbeddingPreflightSeverity = 'none' | 'soft' | 'strong';

export interface EmbeddingVectorIdentity {
  layer: VectorLayerId;
  mode: EmbeddingMode;
  text_builder_version: string;
  hard_key: string;
  label: string;
  dimension: number | null;
  identity_known: boolean;
  provenance: Record<string, string | number | null>;
}

export interface EmbeddingConfigPreflightWarning {
  layer: VectorLayerId;
  severity: 'soft' | 'strong';
  reason: 'hard_identity_changed' | 'remote_provider_changed' | 'vector_availability_changed' | string;
  ready_count: number;
  current: EmbeddingVectorIdentity | null;
  proposed: EmbeddingVectorIdentity | null;
}

export interface EmbeddingConfigPreflight {
  severity: EmbeddingPreflightSeverity;
  requires_rebuild: boolean;
  ready_counts: Record<VectorLayerId, number>;
  ready_total: number;
  warnings: EmbeddingConfigPreflightWarning[];
  current_identities: Record<VectorLayerId, EmbeddingVectorIdentity | null>;
  proposed_identities: Record<VectorLayerId, EmbeddingVectorIdentity | null>;
}

export type OnboardingConfigUpdate = Pick<UserPreferences, 'language' | 'communication_language'> &
  { revision: string; llm: LLMConfig };

export type OnboardingStatus = components['schemas']['OnboardingStatusDataModel'];

export const DEFAULT_LLM_CAPABILITIES: LLMCapabilities = {
  vision: false,
  image_output: false,
  tool_calling: true,
  reasoning: true,
  embedding: false,
};

export const DEFAULT_LLM_LIMITS: LLMLimits = {
  context_window: null,
  max_output_tokens: null,
  max_tool_schemas: null,
  max_schema_tokens: null,
};

export const DEFAULT_LLM_CUSTOM_PROVIDER_META: LLMCustomProviderMeta = {
  enabled: true,
  display_name: 'Custom Provider',
  fields: {
    custom_name: { visible: true, required: true },
    api_format: { visible: true, required: true, options: ['openai', 'anthropic'] },
    model: { visible: true, required: true },
    api_key: { visible: true, required: true },
    base_url: { visible: true, required: false },
  },
  capabilities: DEFAULT_LLM_CAPABILITIES,
  limits: DEFAULT_LLM_LIMITS,
  provider_options_example: {},
};

export interface ResolvedProviderModels {
  chat_models: LLMResolvedChatModelMeta[];
  embedding_models: LLMResolvedEmbeddingModelMeta[];
  image_generation_models: LLMResolvedImageGenerationModelMeta[];
}

export const resolveProviderModels = (
  registry: LLMProviderRegistry,
  providerId: string,
  provider?: LLMProviderConfig
): ResolvedProviderModels => {
  const resolvedProviderMeta =
    registry.providers.find((item) => item.id === providerId) ||
    registry.providers.find((item) => item.id === provider?.provider_type);
  return {
    chat_models: [...(resolvedProviderMeta?.resolved_chat_models || [])],
    embedding_models: [...(resolvedProviderMeta?.resolved_embedding_models || [])],
    image_generation_models: [...(resolvedProviderMeta?.resolved_image_generation_models || [])],
  };
};

const defaultSelection = (overrides: Partial<LLMCapabilities> = {}): LLMSelectionConfig => ({
  provider_id: '',
  model: '',
  embedding_dimension: null,
  capability_override_enabled: false,
  capabilities: { ...DEFAULT_LLM_CAPABILITIES, ...overrides },
  limits: { ...DEFAULT_LLM_LIMITS },
  provider_options: {},
});

export const DEFAULT_SYSTEM_CONFIG: SystemConfig = {
  speech: {
    asr: { enabled: false, mode: 'local', local_model_id: 'sensevoice-zh-en-ja-ko-yue', provider_id: '', language: 'auto' },
    tts: { engine: 'local', provider_id: null, local_model: 'voxcpm2-8bit', local_voice: '', local_speed: 1,
      local_model_path: '', local_codec_path: '', voice_description: '', reference_audio: '', voice_seed: 42, voice_presets: [],
      remote_model: '', remote_voice: '', remote_speed: 1, instructions: '', emotion: '' },
  },
  agent: {
    name: 'magi-agent',
    description: 'Magi AI Agent Framework',
  },
  llm: {
    providers: {},
    selections: {
      auxiliary: defaultSelection(),
      core: defaultSelection(),
      memory_summarizer: defaultSelection(),
      embedding: defaultSelection({ embedding: true }),
      image_generation: defaultSelection({ image_output: true }),
    },
    model_runtime_overrides: {},
  },
  memory: {
    embedding: {
      mode: 'off',
      local: {
        model_source: 'managed',
        managed_model_id: null,
        model_dir_path: null,
        idle_timeout_seconds: 1800,
        variant: null,
      },
    },
    reranker: {
      top_k: 8,
      cross_encoder: {
        enabled: false,
        managed_model_id: null,
      },
    },
    query_expansion: {
      enabled: true,
      max_expansions: 2,
    },
    entity_semantic_edges: { enabled: false },
    privacy_filter: {
      enabled: true,
      default_action: 'local_only',
      blocked_domain_patterns: [],
      blocked_path_patterns: [],
      redact_cloud_egress: true,
    },
    graph_spreading: {
      enabled: true,
    },
    retention_days: 90,
    external_memory_use: 'query_only',
    owner_channel_refs: [],
    history_behavior: 'archive',
    history_performance: { mode: 'auto', cache_mib: null, prewarm: null },
    background_llm_daily_token_budget: 0,
    l0: {
      enabled: true,
      checkpoint_interval_seconds: 30,
      attention_update_turn_threshold: 3,
      attention_update_idle_seconds: 30,
      attention_update_max_delay_seconds: 90,
    },
    l1: {
      enabled: true,
      retention_days: 90,
      vectors_enabled: true,
    },
    l2: {
      enabled: true,
      vectors_enabled: true,
      batch_flush_interval_seconds: 60,
      auto_extract_relations: true,
      shadow_conflict_notification_enabled: true,
      portrait_projection_refresh_delay_seconds: 120,
    },
    l3: {
      enabled: true,
      retention_days: 365,
      vectors_enabled: true,
      llm_summary_enabled: true,
      hour_llm_summary_enabled: false,
      temporal_llm_timeout_seconds: null,
      temporal_llm_min_event_count: 2,
    },
    l4: {
      enabled: true,
      vectors_enabled: true,
      inactive_skill_retention_days: 30,
      inactive_skill_min_attempts: 5,
    },
  },
  preferences: {
    onboarding_completed: false,
    first_conversation_completed: false,
    developer_mode: false,
    scenario: null,
    language: 'zh',
    communication_language: 'auto',
    close_to_tray_enabled: true,
    desktop_notifications_enabled: true,
    desktop_notification_previews_enabled: true,
    auto_start_enabled: false,
    start_minimized: false,
    skip_quit_confirmation: false,
    default_chat_workspace_path: null,
    streaming_chat_enabled: false,
    conversation_rhythm_enabled: true,
    allow_media_grounding_for_conversation: true,
    allow_interjection: false,
    allow_ask_in_background: false,
    ambient_ip_location_enabled: false,
    manual_entry_weather_enrichment_enabled: false,
  },
  network: {
    enabled: false,
    proxy_type: 'http',
    host: '127.0.0.1',
    port: 7890,
    username: '',
    password: '',
  },
  diagnostics: {
    full_content_logging_enabled: false,
  },
  personality: DEFAULT_PERSONALITY_CONFIG,
  personalitySettings: DEFAULT_PERSONALITY_SETTINGS_CONFIG,
  skills: [],
  timeline: {
    sources: {
      photo_library: {
        enabled: false,
        sync_mode: 'manual',
        sync_interval_minutes: 60,
        default_retention_mode: 'analyze_only',
        storage_mode: 'external_reference',
        fetch_page_content: false,
        edge_whitelist: ['CAPTURED', 'RELATED_TO', 'INTERACTED_WITH', 'CREATED'],
      },
    },
  },
};

export function toCenterConfig(config: Partial<SystemConfig>) {
  if (!config.preferences) return { ...config };
  const { language: _language, ...preferences } = withoutDevicePreferences(config.preferences);
  return { ...config, preferences };
}

export const configApi = {
  get: () => api.get<unknown>('/config/').then(parseConfigResponse),
  update: async (config: Partial<SystemConfig>) => {
    const owner = getRuntimeGeneration();
    const response = parseConfigResponse(await api.put<unknown>('/config/', toCenterConfig(config)));
    if (response.success && response.data) seedSystemConfigCache(response.data, owner);
    return response;
  },
  embeddingPreflight: async (config: Partial<SystemConfig>): Promise<EmbeddingConfigPreflight> =>
    unwrapGatewayPayload(await api.post<EmbeddingConfigPreflight>('/config/embedding-preflight', toCenterConfig(config))),
  getTemplate: () => api.get<unknown>('/config/template').then(parseConfigResponse),
  test: (config: Partial<SystemConfig>) => api.post<SystemConfig>('/config/test', toCenterConfig(config)),
  getLLMProviderCatalog: async (): Promise<LLMProviderCatalog> =>
    unwrapGatewayPayload(await api.get<LLMProviderCatalog>('/llm/providers/catalog')),
  resolveLLMProviderCatalog: async (payload: LLMProviderCatalogResolveRequest): Promise<LLMProviderCatalog> =>
    unwrapGatewayPayload(await api.post<LLMProviderCatalog>('/llm/providers/catalog', payload)),
  getLLMCustomProviderTemplate: async (): Promise<LLMCustomProviderTemplateData> =>
    unwrapGatewayPayload(await api.get<LLMCustomProviderTemplateData>('/llm/providers/custom-template')),
  discoverLLMProviderModels: async (payload: DiscoverLLMProviderModelsRequest, signal: AbortSignal): Promise<DiscoverLLMProviderModelsResponse> =>
    discoveredModels.parse(unwrapGatewayPayload(await api.post<unknown>('/llm/providers/discover-models', payload, { signal }))),
  testLLMProviderConnection: async (payload: TestLLMProviderConnectionRequest): Promise<TestLLMProviderConnectionResponse> =>
    unwrapGatewayPayload(await api.post<TestLLMProviderConnectionResponse>('/llm/providers/test', payload)),
  getOnboardingStatus: () => api.get<unknown>('/config/onboarding-status').then(parseOnboardingStatusResponse),
  getOnboardingTemplate: () => api.get<unknown>('/config/onboarding-template').then(parseOnboardingTemplateResponse),
  updateOnboardingDraft: (config: OnboardingConfigUpdate) =>
    api.put<unknown>('/config/onboarding-draft', config).then(parseConfigResponse),
  prepareOnboarding: ({ revision }: Pick<OnboardingConfigUpdate, 'revision'>) =>
    api.post<unknown>('/config/onboarding-prepare', { revision }).then(parseConfigResponse),
  completeOnboarding: async ({ revision }: Pick<OnboardingConfigUpdate, 'revision'>) => {
    const receipt = parseConfigResponse(await api.post<unknown>('/config/onboarding-complete', { revision }));
    if (!receipt.success || !receipt.data?.preferences.onboarding_completed) {
      throw new ApiContractError('onboarding completion');
    }
    return receipt;
  },
  testTelegramConnection: (payload: { bot_token: string; proxy?: string }) =>
    api.post<{ success: boolean; message: string; bot_username?: string; bot_id?: number }>(
      '/config/channels/telegram/test',
      payload,
    ),
  getSecurityStatus: async (): Promise<SecurityStatusData> =>
    api.get<unknown>('/config/security-status').then(parseSecurityStatusResponse),
  testPrivacyFilter: async (payload: PrivacyFilterTestRequest): Promise<PrivacyFilterTestResult> =>
    api.post<unknown>('/config/privacy-filter/test', payload).then(parsePrivacyFilterTestResponse),
};

export default configApi;
