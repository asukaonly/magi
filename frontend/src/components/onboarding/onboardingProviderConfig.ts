import type {
  LLMConfig,
  LLMProvider,
  LLMProviderConfig,
  LLMProviderMeta,
  LLMProviderRegistry,
  LLMScenario,
} from '@/api/modules/config';
import {
  applySelectionDefaults,
  cloneLLMConfig,
  cloneProvider,
  cloneSelection,
  isProviderAllowedForScenario,
  resolveProviderDefaultModel,
} from '@/components/config-forms/llm-form-state';

export function providerRequiresApiKey(provider: LLMProviderConfig): boolean {
  return provider.provider_type !== 'custom' || (provider.api_format || 'openai') !== 'openai';
}

export function isMaskedApiKey(value?: string | null): boolean {
  return value === '***';
}

export function updateCommonBaseUrl(provider: LLMProviderConfig, baseUrl: string): void {
  provider.base_url = baseUrl;
  for (const service of [provider.services.chat, provider.services.embedding, provider.services.image_generation, provider.services.tts]) {
    service.base_url = '';
  }
}

export function isValidConfig(value: LLMConfig): boolean {
  const coreProviderId = value.selections?.core?.provider_id || '';
  const provider = value.providers?.[coreProviderId];
  if (!provider?.enabled || !provider.services?.chat?.enabled) {
    return false;
  }

  const hasCore = Boolean(value.selections?.core?.model);
  if (!hasCore) {
    return false;
  }

  if (provider.provider_type === 'custom') {
    const hasBaseUrl = Boolean((provider.base_url || provider.services.chat.base_url || '').trim());
    const hasApiKey = Boolean((provider.api_key || provider.services.chat.api_key || '').trim());
    return hasBaseUrl && (!providerRequiresApiKey(provider) || hasApiKey);
  }

  return Boolean((provider.api_key || provider.services.chat.api_key || '').trim());
}

function cloneServiceConnection(
  value?: Partial<LLMProviderConfig['services']['chat']>,
  defaultEnabled = true
): LLMProviderConfig['services']['chat'] {
  return {
    enabled: value?.enabled ?? defaultEnabled,
    api_key: value?.api_key || '',
    base_url: value?.base_url || '',
  };
}

function cloneImageService(
  value?: Partial<LLMProviderConfig['services']['image_generation']>
): LLMProviderConfig['services']['image_generation'] {
  return {
    ...cloneServiceConnection(value, false),
    timeout: value?.timeout ?? 180,
    native_protocol: value?.native_protocol ?? null,
  };
}

function cloneTtsService(
  value?: Partial<LLMProviderConfig['services']['tts']>
): LLMProviderConfig['services']['tts'] {
  return {
    ...cloneServiceConnection(value, false),
    protocol: value?.protocol ?? 'openai',
  };
}

export function getProviderType(meta: LLMProviderMeta): LLMProvider {
  return (meta.provider_type || meta.id) as LLMProvider;
}

export function createProviderFromMeta(meta: LLMProviderMeta, existing?: LLMProviderConfig): LLMProviderConfig {
  const providerType = getProviderType(meta);
  const apiKey = existing?.api_key || existing?.services?.chat?.api_key || '';
  const baseUrl = existing?.base_url || meta.default_base_url || '';

  return cloneProvider({
    enabled: true,
    provider_type: providerType,
    display_name: existing?.display_name || meta.display_name || meta.id,
    provider_plan: existing?.provider_plan || meta.provider_plan || null,
    api_key: apiKey,
    base_url: baseUrl,
    services: {
      chat: { enabled: true, api_key: apiKey, base_url: existing?.services?.chat?.base_url || '' },
      embedding: {
        enabled: existing?.services?.embedding?.enabled ?? Boolean(meta.resolved_embedding_models?.length),
        api_key: existing?.services?.embedding?.api_key || '',
        base_url: existing?.services?.embedding?.base_url || '',
      },
      image_generation: cloneImageService(existing?.services?.image_generation),
      asr: existing?.services?.asr ?? { enabled: false, model: null, timeout: 90 },
      tts: cloneTtsService(existing?.services?.tts),
    },
    api_format: existing?.api_format || meta.api_format || 'openai',
    custom_models: existing?.custom_models || [],
    custom_default_model: existing?.custom_default_model || '',
    model_metadata_overrides: existing?.model_metadata_overrides || {},
  });
}

export function createCustomProvider(
  displayName: string,
  defaults?: LLMProviderConfig | null,
  existing?: LLMProviderConfig
): LLMProviderConfig {
  const source = existing || defaults || undefined;
  const apiKey = source?.api_key || source?.services?.chat?.api_key || '';
  const baseUrl = source?.base_url || source?.services?.chat?.base_url || '';

  return cloneProvider({
    enabled: true,
    provider_type: 'custom',
    display_name: existing?.display_name || displayName,
    provider_plan: source?.provider_plan || null,
    api_key: apiKey,
    base_url: baseUrl,
    services: {
      chat: { enabled: true, api_key: apiKey, base_url: source?.services?.chat?.base_url || '' },
      embedding: cloneServiceConnection(source?.services?.embedding, false),
      image_generation: cloneImageService(source?.services?.image_generation),
      asr: source?.services?.asr ?? { enabled: false, model: null, timeout: 90 },
      tts: cloneTtsService(source?.services?.tts),
    },
    api_format: source?.api_format || 'openai',
    custom_models: source?.custom_models || [],
    custom_default_model: source?.custom_default_model || source?.custom_models?.[0] || '',
    model_metadata_overrides: source?.model_metadata_overrides || {},
  });
}

function buildSelection(
  registry: LLMProviderRegistry,
  providerId: string,
  provider: LLMProviderConfig,
  scenario: LLMScenario,
  model: string
) {
  // Clearing a required custom model must not silently select the other input's model.
  if (provider.provider_type === 'custom' && scenario === 'core' && !model.trim()) {
    return cloneSelection({ provider_id: providerId, model: '' });
  }
  const selection = cloneSelection({ provider_id: providerId, model });
  applySelectionDefaults(selection, registry, providerId, provider, scenario);
  if (model && !selection.model) {
    selection.model = model;
  }
  return selection;
}

function resolveScenarioModel(
  registry: LLMProviderRegistry,
  providerId: string,
  provider: LLMProviderConfig,
  scenario: LLMScenario,
  explicitModel?: string
): string {
  if (explicitModel !== undefined) {
    return explicitModel;
  }

  return resolveProviderDefaultModel(registry, providerId, provider, scenario);
}

function withCustomModels(provider: LLMProviderConfig, coreModel: string, contextModel: string): LLMProviderConfig {
  if (provider.provider_type !== 'custom') {
    return provider;
  }

  const models = Array.from(new Set([coreModel, contextModel].map((item) => item.trim()).filter(Boolean)));
  return cloneProvider({
    ...provider,
    custom_models: models,
    custom_default_model: coreModel.trim() || models[0] || '',
  });
}

export function buildNextConfig(
  value: LLMConfig,
  registry: LLMProviderRegistry,
  providerId: string,
  providerInput: LLMProviderConfig,
  overrides: Partial<Record<'core' | 'auxiliary' | 'embedding', string>> = {}
): LLMConfig {
  const currentCore = value.selections?.core?.provider_id === providerId ? value.selections.core.model : undefined;
  const currentContext =
    value.selections?.auxiliary?.provider_id === providerId ? value.selections.auxiliary.model : undefined;

  const coreModel = resolveScenarioModel(
    registry,
    providerId,
    providerInput,
    'core',
    overrides.core ?? currentCore
  );
  const contextModel = resolveScenarioModel(
    registry,
    providerId,
    providerInput,
    'auxiliary',
    overrides.auxiliary ?? currentContext
  );
  const provider = withCustomModels(providerInput, coreModel, contextModel || coreModel);
  const embeddingModel = resolveScenarioModel(
    registry,
    providerId,
    provider,
    'embedding',
    overrides.embedding
  );

  const next = cloneLLMConfig(value);
  next.providers = { [providerId]: provider };
  next.selections.core = buildSelection(registry, providerId, provider, 'core', coreModel);
  next.selections.auxiliary = buildSelection(
    registry,
    providerId,
    provider,
    'auxiliary',
    contextModel || coreModel
  );
  next.selections.memory_summarizer = isProviderAllowedForScenario(
    registry,
    provider,
    'memory_summarizer'
  )
    ? cloneSelection(next.selections.core)
    : cloneSelection();
  next.selections.embedding =
    embeddingModel && provider.services.embedding.enabled
      ? buildSelection(registry, providerId, provider, 'embedding', embeddingModel)
      : cloneSelection();
  next.selections.image_generation = cloneSelection();
  next.model_runtime_overrides = { ...(value.model_runtime_overrides || {}) };
  return next;
}

export function findExistingProviderByType(value: LLMConfig, providerType: LLMProvider | 'custom') {
  return Object.entries(value.providers || {}).find(([, provider]) => provider.provider_type === providerType);
}

export function getActiveProviderId(value: LLMConfig): string {
  return value.selections?.core?.provider_id || Object.keys(value.providers || {})[0] || '';
}

/** Compare editable fields only. Catalog resolution can also change derived model metadata. */
export function hasProviderDraft(value: LLMConfig, defaults: LLMConfig | null): boolean {
  const id = getActiveProviderId(value);
  const current = value.providers[id];
  if (!current) return false;
  // Restored providers have no fresh template and may include masked credentials.
  const initial = defaults?.providers[id];
  if (!defaults || !initial) return true;
  return current.api_key !== initial.api_key
    || current.services.chat.api_key !== initial.services.chat.api_key
    || current.base_url !== initial.base_url
    || current.services.chat.base_url !== initial.services.chat.base_url
    || current.provider_plan !== initial.provider_plan
    || current.api_format !== initial.api_format
    || current.display_name !== initial.display_name
    || value.selections.core.model !== defaults.selections.core.model
    || value.selections.auxiliary.model !== defaults.selections.auxiliary.model;
}
