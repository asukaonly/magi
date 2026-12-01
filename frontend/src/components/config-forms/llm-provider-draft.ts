import type {
  LLMProvider,
  LLMProviderConfig,
  LLMProviderConnectionConfig,
  LLMProviderRegistry,
} from '@/api/modules/config';

import { cloneProvider } from './llm-form-state';

type ProviderTemplate = LLMProviderRegistry['providers'][number];
const cloneConnection = (value?: Partial<LLMProviderConnectionConfig>, defaultEnabled = true): LLMProviderConnectionConfig => ({
  enabled: value?.enabled ?? defaultEnabled,
  api_key: value?.api_key || '',
  base_url: value?.base_url || '',
});

export const createProviderFromTemplate = (
  template: ProviderTemplate | null,
  customProviderDefaults: LLMProviderConfig | null | undefined,
  customDisplayName: string
): LLMProviderConfig => {
  if (!template) {
    const customDefaults = customProviderDefaults ? cloneProvider(customProviderDefaults) : undefined;
    return cloneProvider({
      enabled: true,
      provider_type: 'custom',
      display_name: customDefaults?.display_name || customDisplayName,
      provider_plan: customDefaults?.provider_plan || null,
      api_key: customDefaults?.api_key || '',
      base_url: customDefaults?.base_url || '',
      services: {
        chat: cloneConnection(customDefaults?.services?.chat, true),
        embedding: cloneConnection(customDefaults?.services?.embedding, false),
        image_generation: {
          ...cloneConnection(customDefaults?.services?.image_generation, false),
          timeout: customDefaults?.services?.image_generation?.timeout ?? 180,
          native_protocol: customDefaults?.services?.image_generation?.native_protocol ?? null,
        },
        asr: customDefaults?.services?.asr ?? { enabled: false, model: null, timeout: 90 },
        tts: {
          ...cloneConnection(customDefaults?.services?.tts, false),
          protocol: customDefaults?.services?.tts?.protocol ?? 'openai',
        },
      },
      api_format: customDefaults?.api_format || 'openai',
      custom_models: customDefaults?.custom_models || [],
      custom_default_model: customDefaults?.custom_default_model || '',
      model_metadata_overrides: customDefaults?.model_metadata_overrides || {},
    });
  }

  const providerType = (template.provider_type || template.id) as LLMProvider;
  return cloneProvider({
    enabled: true,
    provider_type: providerType,
    display_name: template.display_name || template.id,
    provider_plan: template.provider_plan || null,
    api_key: '',
    base_url: template.default_base_url || '',
    services: {
      chat: { enabled: true, api_key: '', base_url: '' },
      embedding: {
        enabled: Boolean(template.resolved_embedding_models?.length),
        api_key: '',
        base_url: '',
      },
      image_generation: {
        enabled: false,
        api_key: '',
        base_url: '',
        timeout: 180,
        native_protocol: null,
      },
      asr: { enabled: false, model: null, timeout: 90 },
      tts: {
        enabled: false,
        api_key: '',
        base_url: '',
        protocol: 'openai',
      },
    },
    api_format: template.api_format,
    custom_models: [],
    custom_default_model: '',
    model_metadata_overrides: {},
  });
};

export type ServiceName = 'chat' | 'embedding' | 'image_generation' | 'tts';
export type VisibleServiceName = Exclude<ServiceName, 'tts'>;
export const SERVICE_NAMES: VisibleServiceName[] = ['chat', 'embedding', 'image_generation'];

export const getInitialExpandedServices = (provider?: LLMProviderConfig | null): Record<VisibleServiceName, boolean> => {
  if (!provider || provider.provider_type !== 'custom') {
    return { chat: false, embedding: false, image_generation: false };
  }

  return {
    chat: Boolean(provider.services.chat.enabled),
    embedding: Boolean(provider.services.embedding.enabled),
    image_generation: Boolean(provider.services.image_generation.enabled),
  };
};
