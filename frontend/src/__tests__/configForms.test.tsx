import { useProviderCatalog } from '../components/config-forms/useProviderCatalog';
import React from 'react';
import { act, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi, beforeEach } from 'vitest';

import { configApi, DEFAULT_SYSTEM_CONFIG, type LLMConfig } from '../api/modules/config';
import LLMForm from '../components/config-forms/LLMForm';
import { ChatModelNotice } from '../components/config-forms/ChatModelNotice';
import { buildRegistryFromCatalog, normalizeLLMConfig } from '../components/config-forms/llm-form-state';
import { LLMRerankerModelPanel } from '../components/config-forms/LLMRerankerModelPanel';

function LLMFormHarness({ initialValue, ...props }: Omit<React.ComponentProps<typeof LLMForm>, 'value' | 'onChange'> & { initialValue: LLMConfig }) {
  const [value, setValue] = React.useState(initialValue);
  return <LLMForm {...props} value={value} onChange={setValue} />;
}

vi.mock('../api/modules/config', async () => {
  const actual = await vi.importActual<typeof import('../api/modules/config')>('../api/modules/config');
  const providerRegistry: any = {
    providers: [
      {
        id: 'openai',
        display_name: 'OpenAI',
        description: 'General purpose',
        chat_model_notices: [{
          models: ['gpt-4o'], hosts: ['api.openai.com'], provider_plan: null, kind: 'retirement',
          replacement: 'gpt-6-luna', shutdown_date: '2027-01-14',
        }],
        icon: 'openai',
        default_model: 'gpt-5.2',
        default_classify_model: 'gpt-4.1-mini',
        default_base_url: 'https://api.openai.com/v1',
        chat_models: [
          {
            id: 'gpt-5.2',
            label: 'GPT-5.2',
            capabilities: {
              vision: true,
              image_output: false,
              tool_calling: true,
              reasoning: true,
              embedding: false,
            },
            limits: {
              context_window: 400000,
              max_output_tokens: 128000,
            },
            provider_options_example: {},
          },
          {
            id: 'gpt-4.1-mini',
            label: 'GPT-4.1 Mini',
            capabilities: {
              vision: true,
              image_output: false,
              tool_calling: true,
              reasoning: true,
              embedding: false,
            },
            limits: {
              context_window: 128000,
              max_output_tokens: 32000,
            },
            provider_options_example: {},
          },
        ],
        embedding_models: [
          {
            id: 'text-embedding-3-small',
            label: 'Text Embedding 3 Small',
            dimensions: [1536, 512],
          },
        ],
        image_generation_models: [
          {
            id: 'gpt-image-1',
            label: 'GPT Image 1',
            supported_sizes: ['1024x1024'],
            supported_qualities: ['standard'],
            supports_seed: false,
            supports_negative_prompt: false,
            supports_reference: true,
            max_n: 4,
            native_protocol: 'openai_images',
          },
        ],
        fields: {
          api_key: { visible: true, required: true },
          base_url: { visible: true, required: false },
        },
      },
      {
        id: 'anthropic',
        display_name: 'Anthropic',
        description: 'Reasoning',
        icon: 'anthropic',
        default_model: 'claude-sonnet-4-6',
        default_base_url: 'https://api.anthropic.com/v1',
        chat_models: [
          {
            id: 'claude-sonnet-4-6',
            label: 'Claude Sonnet 4.6',
            capabilities: {
              vision: true,
              image_output: false,
              tool_calling: true,
              reasoning: true,
              embedding: false,
            },
            limits: {
              context_window: 200000,
              max_output_tokens: 64000,
            },
            provider_options_example: {},
          },
        ],
        fields: {
          api_key: { visible: true, required: true },
          base_url: { visible: true, required: false },
        },
      },
      {
        id: 'glm',
        display_name: 'Z.ai',
        description: 'Fast',
        icon: 'zai',
        default_model: 'glm-5',
        default_classify_model: 'glm-5',
        default_base_url: 'https://open.bigmodel.cn/api/paas/v4',
        chat_models: [
          {
            id: 'glm-5',
            label: 'GLM-5',
            capabilities: {
              vision: false,
              image_output: false,
              tool_calling: true,
              reasoning: true,
              embedding: false,
            },
            limits: {
              context_window: 128000,
              max_output_tokens: 32000,
            },
            provider_options_example: {
              thinking: { type: 'disabled' },
            },
          },
        ],
        embedding_models: [
          {
            id: 'embedding-3',
            label: 'Embedding-3',
            dimensions: [1024],
          },
        ],
        plans: [
          {
            id: 'codeplan',
            display_name: 'Z.ai CodePlan',
            default_model: 'glm-5',
            default_classify_model: 'glm-5-code',
            default_base_url: 'https://open.bigmodel.cn/api/coding/paas/v4',
            allowed_scenarios: ['context_compact', 'auxiliary', 'core'],
            endpoints: [
              {
                id: 'china',
                label: 'China',
                country: 'China',
                base_url: 'https://open.bigmodel.cn/api/coding/paas/v4',
                api_format: 'openai',
              },
              {
                id: 'global',
                label: 'Global',
                base_url: 'https://api.z.ai/api/coding/paas/v4',
                api_format: 'openai',
              },
            ],
            embedding_models: [],
            image_generation_models: [],
            chat_models: [
              {
                id: 'glm-5',
                label: 'GLM-5',
                capabilities: {
                  vision: false,
                  image_output: false,
                  tool_calling: true,
                  reasoning: true,
                  embedding: false,
                },
                limits: {
                  context_window: 128000,
                  max_output_tokens: 32000,
                },
                provider_options_example: {
                  thinking: { type: 'disabled' },
                },
              },
              {
                id: 'glm-5-code',
                label: 'GLM-5 Code',
                capabilities: {
                  vision: false,
                  image_output: false,
                  tool_calling: true,
                  reasoning: true,
                  embedding: false,
                },
                limits: {
                  context_window: 128000,
                  max_output_tokens: 32000,
                },
                provider_options_example: {
                  thinking: { type: 'disabled' },
                },
              },
            ],
          },
        ],
        fields: {
          api_key: { visible: true, required: true },
          base_url: { visible: true, required: false },
        },
      },
      {
        id: 'gemini',
        display_name: 'Google Gemini',
        description: 'Multimodal models from Google',
        icon: 'gemini',
        default_model: 'gemini-2.5-flash',
        default_base_url: 'https://generativelanguage.googleapis.com/v1beta/openai',
        chat_models: [
          {
            id: 'gemini-2.5-flash',
            label: 'Gemini 2.5 Flash',
            capabilities: {
              vision: true,
              image_output: false,
              tool_calling: true,
              reasoning: true,
              embedding: false,
            },
            limits: {
              context_window: 1048576,
              max_output_tokens: 65536,
            },
            provider_options_example: {},
          },
        ],
        fields: {
          api_key: { visible: true, required: true },
          base_url: { visible: true, required: false },
        },
      },
      {
        id: 'grok',
        display_name: 'xAI Grok',
        description: 'OpenAI-compatible Grok models from xAI',
        icon: 'grok',
        default_model: 'grok-4.3',
        default_base_url: 'https://api.x.ai/v1',
        chat_models: [
          {
            id: 'grok-4.3',
            label: 'Grok 4.3',
            capabilities: {
              vision: true,
              image_output: false,
              tool_calling: true,
              reasoning: true,
              embedding: false,
            },
            limits: {
              context_window: 1000000,
              max_output_tokens: 65536,
            },
            provider_options_example: {},
          },
        ],
        fields: {
          api_key: { visible: true, required: true },
          base_url: { visible: true, required: false },
        },
      },
      {
        id: 'deepseek',
        display_name: 'DeepSeek',
        description: 'Reasoning and coding models',
        icon: 'deepseek',
        default_model: 'deepseek-v4-flash',
        default_base_url: 'https://api.deepseek.com',
        chat_models: [
          {
            id: 'deepseek-v4-flash',
            label: 'DeepSeek V4 Flash',
            capabilities: {
              vision: false,
              image_output: false,
              tool_calling: true,
              reasoning: true,
              embedding: false,
            },
            limits: {
              context_window: 128000,
              max_output_tokens: 8192,
            },
            provider_options_example: {},
          },
        ],
        fields: {
          api_key: { visible: true, required: true },
          base_url: { visible: true, required: false },
        },
      },
      {
        id: 'kimi',
        display_name: 'Kimi',
        description: 'Long context models from Moonshot AI',
        icon: 'kimi',
        default_model: 'moonshot-v1-32k',
        default_base_url: 'https://api.moonshot.cn/v1',
        chat_models: [
          {
            id: 'moonshot-v1-32k',
            label: 'Moonshot V1 32K',
            capabilities: {
              vision: false,
              image_output: false,
              tool_calling: true,
              reasoning: true,
              embedding: false,
            },
            limits: {
              context_window: 32768,
              max_output_tokens: 8192,
            },
            provider_options_example: {},
          },
        ],
        fields: {
          api_key: { visible: true, required: true },
          base_url: { visible: true, required: false },
        },
      },
      {
        id: 'minimax',
        display_name: 'MiniMax',
        description: 'General multimodal models from MiniMax',
        icon: 'minimax',
        default_model: 'MiniMax-M2.5',
        default_base_url: 'https://api.minimaxi.com/v1',
        chat_models: [
          {
            id: 'MiniMax-M2.5',
            label: 'MiniMax M2.5',
            capabilities: {
              vision: true,
              image_output: false,
              tool_calling: true,
              reasoning: true,
              embedding: false,
            },
            limits: {
              context_window: 1000192,
              max_output_tokens: 8192,
            },
            provider_options_example: {},
          },
        ],
        fields: {
          api_key: { visible: true, required: true },
          base_url: { visible: true, required: false },
        },
      },
    ],
    custom_provider: {
      enabled: true,
      display_name: 'Custom Provider',
      fields: {
        custom_name: { visible: true, required: true },
        api_format: { visible: true, required: true, options: ['openai', 'anthropic'] },
        model: { visible: true, required: true },
        api_key: { visible: true, required: true },
        base_url: { visible: true, required: false },
      },
      capabilities: {
        vision: false,
        image_output: false,
        tool_calling: true,
        reasoning: true,
        embedding: false,
      },
      limits: {
        context_window: null,
        max_output_tokens: null,
      },
      provider_options_example: {},
    },
  };

  const defaultCustomProvider = {
    enabled: true,
    provider_type: 'custom' as const,
    display_name: '',
    services: {
      chat: { enabled: true, api_key: '', base_url: '' },
      embedding: { enabled: false, api_key: '', base_url: '' },
      image_generation: { enabled: false, api_key: '', base_url: '', timeout: 180, native_protocol: null },
      asr: { enabled: false, model: null, timeout: 90 },
      tts: { enabled: false, api_key: '', base_url: '', protocol: 'openai' as const },
    },
    api_format: 'openai' as const,
    custom_models: [],
    custom_default_model: '',
    model_metadata_overrides: {},
  };

  const defaultChatModalities = (capabilities: Record<string, boolean>) => ({
    input: capabilities.vision ? ['text', 'image'] : ['text'],
    output: capabilities.image_output ? ['text', 'image'] : ['text'],
  });

  const defaultEmbeddingModalities = (capabilities: Record<string, boolean>) => ({
    input: capabilities.vision ? ['text', 'image'] : ['text'],
    output: capabilities.image_output ? ['embedding', 'image'] : ['embedding'],
  });

  const detectVendorForTest = (modelId?: string, baseUrl?: string): string => {
    const needleModel = (modelId || '').trim().toLowerCase();
    const needleUrl = (baseUrl || '').trim().toLowerCase();

    if (needleModel.includes('glm-') || needleModel.includes('glm4') || needleModel.includes('glm_') || needleModel.includes('chatglm') || needleModel.includes('codegeex')) {
      return 'glm';
    }
    if (needleModel.includes('qwen') || needleModel.includes('qwq') || needleModel.includes('qvq')) {
      return 'dashscope';
    }
    if (needleModel.includes('claude-')) {
      return 'anthropic';
    }
    if (needleModel.includes('grok-') || needleModel.includes('grok_')) {
      return 'grok';
    }
    if (needleModel.includes('deepseek')) {
      return 'deepseek';
    }
    if (needleModel.includes('gpt-') || needleModel.includes('o1-') || needleModel.includes('o3-') || needleModel.includes('o4-')) {
      return 'openai';
    }

    if (needleUrl.includes('bigmodel.cn') || needleUrl.includes('z.ai') || needleUrl.includes('codeplan')) {
      return 'glm';
    }
    if (needleUrl.includes('dashscope.aliyuncs.com') || needleUrl.includes('dashscope-intl.aliyuncs.com')) {
      return 'dashscope';
    }
    if (needleUrl.includes('api.anthropic.com')) {
      return 'anthropic';
    }
    if (needleUrl.includes('api.x.ai') || needleUrl.includes('x.ai')) {
      return 'grok';
    }
    if (needleUrl.includes('api.deepseek.com')) {
      return 'deepseek';
    }
    if (needleUrl.includes('api.openai.com')) {
      return 'openai';
    }

    return 'generic';
  };

  const builtinProviderVendor: Record<string, string> = {
    openai: 'openai',
    deepseek: 'deepseek',
    local: 'openai',
    anthropic: 'anthropic',
    glm: 'glm',
    dashscope: 'dashscope',
    grok: 'grok',
    gemini: 'generic',
    kimi: 'generic',
    minimax: 'generic',
  };

  const resolveProviderModelsForTest = (provider: Record<string, any>) => {
    const baseBuiltinMeta =
      provider.provider_type === 'custom'
        ? undefined
        : providerRegistry.providers.find((item: any) => item.id === provider.provider_type);
    const selectedPlan = baseBuiltinMeta?.plans?.find((plan: any) => plan.id === provider.provider_plan);
    const builtinMeta = selectedPlan
      ? {
          ...baseBuiltinMeta,
          default_model: selectedPlan.default_model || baseBuiltinMeta.default_model,
          default_classify_model: selectedPlan.default_classify_model || baseBuiltinMeta.default_classify_model,
          default_base_url: selectedPlan.default_base_url || baseBuiltinMeta.default_base_url,
          chat_models: selectedPlan.chat_models ?? baseBuiltinMeta.chat_models,
          embedding_models: selectedPlan.embedding_models ?? baseBuiltinMeta.embedding_models,
          image_generation_models: selectedPlan.image_generation_models ?? baseBuiltinMeta.image_generation_models,
        }
      : baseBuiltinMeta;
    const overrides = provider.model_metadata_overrides || {};
    const customModels = provider.custom_models || [];
    const chatModels = new Map<string, any>();
    const embeddingModels = new Map<string, any>();
    const imageGenerationModels = new Map<string, any>();

    for (const model of builtinMeta?.chat_models || []) {
      const override = overrides[model.id];
      const capabilities = {
        vision: model.capabilities.vision,
        image_output: model.capabilities.image_output,
        tool_calling: model.capabilities.tool_calling,
        reasoning: model.capabilities.reasoning,
        embedding: false,
        ...(override?.capabilities || {}),
      };
      const modalities = defaultChatModalities(capabilities);
      chatModels.set(model.id, {
        id: model.id,
        label: override?.label || model.label || model.id,
        description: override?.description,
        icon: override?.icon,
        source: 'builtin',
        vendor: override?.vendor || model.vendor || builtinProviderVendor[builtinMeta?.id || provider.provider_type] || 'generic',
        hidden: Boolean(override?.hidden),
        preferred: Boolean(override?.preferred),
        capabilities,
        limits: { ...(model.limits || {}), ...(override?.limits || {}) },
        input_modalities: override?.input_modalities || modalities.input,
        output_modalities: override?.output_modalities || modalities.output,
        provider_options_example: override?.provider_options_example || model.provider_options_example || {},
      });
    }

    for (const model of builtinMeta?.embedding_models || []) {
      const override = overrides[model.id];
      const capabilities = {
        vision: false,
        image_output: false,
        tool_calling: false,
        reasoning: false,
        embedding: true,
        ...(override?.capabilities || {}),
      };
      const modalities = defaultEmbeddingModalities(capabilities);
      embeddingModels.set(model.id, {
        id: model.id,
        label: override?.label || model.label || model.id,
        description: override?.description,
        icon: override?.icon,
        source: 'builtin',
        hidden: Boolean(override?.hidden),
        preferred: Boolean(override?.preferred),
        capabilities,
        dimensions: model.dimensions || [],
        limits: { ...(model.limits || {}), ...(override?.limits || {}) },
        input_modalities: override?.input_modalities || modalities.input,
        output_modalities: override?.output_modalities || modalities.output,
        provider_options_example: override?.provider_options_example || model.provider_options_example || {},
      });
    }

    for (const model of builtinMeta?.image_generation_models || []) {
      const override = overrides[model.id];
      imageGenerationModels.set(model.id, {
        id: model.id,
        label: override?.label || model.label || model.id,
        description: override?.description,
        icon: override?.icon,
        source: 'builtin',
        hidden: Boolean(override?.hidden),
        preferred: Boolean(override?.preferred),
        capabilities: {
          vision: false,
          image_output: true,
          tool_calling: false,
          reasoning: false,
          embedding: false,
          ...(override?.capabilities || {}),
        },
        limits: { ...(override?.limits || {}) },
        input_modalities: override?.input_modalities || ['text'],
        output_modalities: override?.output_modalities || ['image'],
        provider_options_example: override?.provider_options_example || model.provider_options_example || {},
      });
    }

    const customBaseCapabilities =
      provider.provider_type === 'custom'
        ? { ...providerRegistry.custom_provider.capabilities }
        : {
            vision: false,
            image_output: false,
            tool_calling: true,
            reasoning: true,
            embedding: false,
          };
    const customBaseLimits =
      provider.provider_type === 'custom'
        ? { ...providerRegistry.custom_provider.limits }
        : { context_window: null, max_output_tokens: null };
    const customProviderOptions =
      provider.provider_type === 'custom'
        ? providerRegistry.custom_provider.provider_options_example || {}
        : {};

    for (const modelId of customModels) {
      if (chatModels.has(modelId)) continue;
      const override = overrides[modelId];
      const capabilities = { ...customBaseCapabilities, ...(override?.capabilities || {}) };
      const modalities = defaultChatModalities(capabilities);
      chatModels.set(modelId, {
        id: modelId,
        label: override?.label || modelId,
        description: override?.description,
        icon: override?.icon,
        source: 'manual',
        vendor: override?.vendor || detectVendorForTest(modelId, provider.services?.chat?.base_url || provider.base_url),
        hidden: Boolean(override?.hidden),
        preferred: Boolean(override?.preferred),
        capabilities,
        limits: { ...customBaseLimits, ...(override?.limits || {}) },
        input_modalities: override?.input_modalities || modalities.input,
        output_modalities: override?.output_modalities || modalities.output,
        provider_options_example: override?.provider_options_example || customProviderOptions,
      });
    }

    for (const [modelId, override] of Object.entries(overrides) as Array<[string, any]>) {
      if (!chatModels.has(modelId) && !override?.capabilities?.embedding && !override?.capabilities?.image_output) {
        const capabilities = { ...customBaseCapabilities, ...(override?.capabilities || {}) };
        const modalities = defaultChatModalities(capabilities);
        chatModels.set(modelId, {
          id: modelId,
          label: override?.label || modelId,
          description: override?.description,
          icon: override?.icon,
          source: 'manual',
          vendor: override?.vendor || detectVendorForTest(modelId, provider.services?.chat?.base_url || provider.base_url),
          hidden: Boolean(override?.hidden),
          preferred: Boolean(override?.preferred),
          capabilities,
          limits: { ...customBaseLimits, ...(override?.limits || {}) },
          input_modalities: override?.input_modalities || modalities.input,
          output_modalities: override?.output_modalities || modalities.output,
          provider_options_example: override?.provider_options_example || customProviderOptions,
        });
      }

      if (override?.capabilities?.embedding && !embeddingModels.has(modelId)) {
        const baseChat = chatModels.get(modelId);
        const capabilities = {
          ...(baseChat?.capabilities || {
            vision: false,
            image_output: false,
            tool_calling: false,
            reasoning: false,
            embedding: true,
          }),
          ...(override?.capabilities || {}),
          embedding: true,
        };
        const modalities = defaultEmbeddingModalities(capabilities);
        embeddingModels.set(modelId, {
          id: modelId,
          label: override?.label || baseChat?.label || modelId,
          description: override?.description || baseChat?.description,
          icon: override?.icon || baseChat?.icon,
          source: baseChat?.source || 'manual',
          hidden: Boolean(override?.hidden),
          preferred: Boolean(override?.preferred),
          capabilities,
          dimensions: [],
          limits: { ...(baseChat?.limits || customBaseLimits), ...(override?.limits || {}) },
          input_modalities: override?.input_modalities || modalities.input,
          output_modalities: override?.output_modalities || modalities.output,
          provider_options_example:
            override?.provider_options_example || baseChat?.provider_options_example || customProviderOptions,
        });
      }
    }

    return {
      chat_models: Array.from(chatModels.values()),
      embedding_models: Array.from(embeddingModels.values()),
      image_generation_models: Array.from(imageGenerationModels.values()),
    };
  };

  const toCatalogProvider = (providerId: string, provider: Record<string, any>) => {
    const baseBuiltinMeta =
      provider.provider_type === 'custom'
        ? undefined
        : providerRegistry.providers.find((item: any) => item.id === provider.provider_type);
    const selectedPlan = baseBuiltinMeta?.plans?.find((plan: any) => plan.id === provider.provider_plan);
    const builtinMeta = selectedPlan
      ? {
          ...baseBuiltinMeta,
          default_model: selectedPlan.default_model || baseBuiltinMeta.default_model,
          default_classify_model: selectedPlan.default_classify_model || baseBuiltinMeta.default_classify_model,
          default_base_url: selectedPlan.default_base_url || baseBuiltinMeta.default_base_url,
          chat_models: selectedPlan.chat_models ?? baseBuiltinMeta.chat_models,
          embedding_models: selectedPlan.embedding_models ?? baseBuiltinMeta.embedding_models,
          image_generation_models: selectedPlan.image_generation_models ?? baseBuiltinMeta.image_generation_models,
        }
      : baseBuiltinMeta;
    const resolved = resolveProviderModelsForTest(provider);
    return {
      ...(builtinMeta || {}),
      id: providerId,
      provider_type: provider.provider_type,
      source: provider.provider_type === 'custom' ? 'custom' : 'builtin',
      display_name: provider.display_name || builtinMeta?.display_name || providerId,
      description: builtinMeta?.description,
      chat_model_notices: builtinMeta?.chat_model_notices,
      icon: provider.provider_type === 'custom' ? 'custom' : builtinMeta?.icon,
      default_model: provider.custom_default_model || builtinMeta?.default_model || resolved.chat_models[0]?.id,
      default_classify_model:
        builtinMeta?.default_classify_model ||
        provider.custom_default_model ||
        builtinMeta?.default_model ||
        resolved.chat_models[0]?.id,
      default_base_url: provider.services?.chat?.base_url || builtinMeta?.default_base_url || '',
      provider_plan: provider.provider_plan || null,
      plans: baseBuiltinMeta?.plans || [],
      api_format: provider.api_format,
      fields: provider.provider_type === 'custom' ? providerRegistry.custom_provider.fields : builtinMeta?.fields,
      resolved_chat_models: resolved.chat_models,
      resolved_embedding_models: resolved.embedding_models,
      resolved_image_generation_models: resolved.image_generation_models,
    };
  };

  const buildCatalog = (providers: Record<string, any> = {}) => {
    const builtinProviders = providerRegistry.providers.map((providerMeta: any) =>
      toCatalogProvider(providerMeta.id, {
        enabled: providers[providerMeta.id]?.enabled ?? false,
        provider_type: providerMeta.id,
        display_name: providers[providerMeta.id]?.display_name || providerMeta.display_name || providerMeta.id,
        services: providers[providerMeta.id]?.services || {
          chat: { enabled: true, api_key: '', base_url: providerMeta.default_base_url || '' },
          embedding: { enabled: Boolean(providerMeta.embedding_models?.length), api_key: '', base_url: providerMeta.default_base_url || '' },
          image_generation: {
            enabled: Boolean(providerMeta.image_generation_models?.length),
            api_key: '',
            base_url: providerMeta.default_base_url || '',
            timeout: 180,
            native_protocol: null,
          },
          asr: { enabled: false, model: null, timeout: 90 },
          tts: { enabled: false, api_key: '', base_url: providerMeta.default_base_url || '', protocol: 'openai' as const },
        },
        api_format: providers[providerMeta.id]?.api_format,
        provider_plan: providers[providerMeta.id]?.provider_plan || null,
        custom_models: providers[providerMeta.id]?.custom_models || [],
        custom_default_model: providers[providerMeta.id]?.custom_default_model || '',
        model_metadata_overrides: providers[providerMeta.id]?.model_metadata_overrides || {},
      })
    );
    const customProviders = Object.entries(providers)
      .filter(([, provider]) => provider?.provider_type === 'custom')
      .map(([providerId, provider]) => toCatalogProvider(providerId, provider));
    return {
      providers: [...builtinProviders, ...customProviders],
    };
  };

  return {
    ...actual,
    configApi: {
      ...actual.configApi,
      getLLMProviderCatalog: vi.fn().mockResolvedValue(buildCatalog()),
      resolveLLMProviderCatalog: vi.fn().mockImplementation(async (payload?: { providers?: Record<string, any> }) =>
        buildCatalog(payload?.providers || {})
      ),
      getLLMCustomProviderTemplate: vi.fn().mockResolvedValue({
        template: providerRegistry.custom_provider,
        defaults: defaultCustomProvider,
      }),
      discoverLLMProviderModels: vi.fn().mockResolvedValue({
        models: ['fetched-model-1', 'fetched-model-2'],
        default_model: 'fetched-model-1',
      }),
      testLLMProviderConnection: vi.fn().mockResolvedValue({
        model: 'gpt-5.2',
        latency_ms: 42,
        preview: 'hello',
      }),
    },
  };
});

describe('config forms', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  const llmValue: LLMConfig = {
    providers: {
      openai: {
        enabled: true,
        provider_type: 'openai',
        display_name: 'OpenAI',
        api_key: 'sk-openai',
        base_url: 'https://api.openai.com/v1',
        services: {
          chat: { enabled: true, api_key: 'sk-openai', base_url: 'https://api.openai.com/v1' },
          embedding: { enabled: true, api_key: 'sk-openai', base_url: 'https://api.openai.com/v1' },
          image_generation: { enabled: true, api_key: 'sk-image-openai', base_url: 'https://api.openai.com/v1', timeout: 180, native_protocol: 'openai_images' },
          asr: { enabled: false, model: null, timeout: 90 },
          tts: { enabled: false, api_key: '', base_url: 'https://api.openai.com/v1', protocol: 'openai' as const },
        },
      },
      anthropic: {
        enabled: false,
        provider_type: 'anthropic',
        display_name: 'Anthropic',
        api_key: '',
        base_url: 'https://api.anthropic.com/v1',
        services: {
          chat: { enabled: true, api_key: '', base_url: 'https://api.anthropic.com/v1' },
          embedding: { enabled: false, api_key: '', base_url: 'https://api.anthropic.com/v1' },
          image_generation: { enabled: false, api_key: '', base_url: 'https://api.anthropic.com/v1', timeout: 180, native_protocol: null },
          asr: { enabled: false, model: null, timeout: 90 },
          tts: { enabled: false, api_key: '', base_url: 'https://api.anthropic.com/v1', protocol: 'openai' as const },
        },
      },
      glm: {
        enabled: true,
        provider_type: 'glm',
        display_name: 'Z.ai',
        api_key: 'sk-glm',
        base_url: 'https://open.bigmodel.cn/api/paas/v4',
        services: {
          chat: { enabled: true, api_key: 'sk-glm', base_url: 'https://open.bigmodel.cn/api/paas/v4' },
          embedding: { enabled: true, api_key: 'sk-glm', base_url: 'https://open.bigmodel.cn/api/paas/v4' },
          image_generation: { enabled: false, api_key: '', base_url: 'https://open.bigmodel.cn/api/paas/v4', timeout: 180, native_protocol: null },
          asr: { enabled: false, model: null, timeout: 90 },
          tts: { enabled: false, api_key: '', base_url: 'https://open.bigmodel.cn/api/paas/v4', protocol: 'openai' as const },
        },
      },
      grok: {
        enabled: false,
        provider_type: 'grok',
        display_name: 'xAI Grok',
        api_key: '',
        base_url: 'https://api.x.ai/v1',
        services: {
          chat: { enabled: true, api_key: '', base_url: 'https://api.x.ai/v1' },
          embedding: { enabled: false, api_key: '', base_url: 'https://api.x.ai/v1' },
          image_generation: { enabled: false, api_key: '', base_url: 'https://api.x.ai/v1', timeout: 180, native_protocol: null },
          asr: { enabled: false, model: null, timeout: 90 },
          tts: { enabled: false, api_key: '', base_url: 'https://api.x.ai/v1', protocol: 'openai' as const },
        },
      },
    },
    selections: {
      auxiliary: {
        provider_id: 'openai',
        model: 'gpt-5.2',
        capability_override_enabled: false,
        capabilities: {
          vision: true,
          image_output: false,
          tool_calling: true,
          reasoning: true,
          embedding: false,
        },
        limits: {
          context_window: 400000,
          max_output_tokens: 128000,
        },
        provider_options: {},
      },
      core: {
        provider_id: 'openai',
        model: 'gpt-5.2',
        capability_override_enabled: false,
        capabilities: {
          vision: true,
          image_output: false,
          tool_calling: true,
          reasoning: true,
          embedding: false,
        },
        limits: {
          context_window: 400000,
          max_output_tokens: 128000,
        },
        provider_options: {},
      },
      memory_summarizer: {
        provider_id: 'openai',
        model: 'gpt-5.2',
        capability_override_enabled: false,
        capabilities: {
          vision: true,
          image_output: false,
          tool_calling: true,
          reasoning: true,
          embedding: false,
        },
        limits: {
          context_window: 400000,
          max_output_tokens: 128000,
        },
        provider_options: {},
      },
      embedding: {
        provider_id: 'openai',
        model: 'text-embedding-3-large',
        capability_override_enabled: false,
        capabilities: {
          vision: false,
          image_output: false,
          tool_calling: false,
          reasoning: false,
          embedding: true,
        },
        limits: {
          context_window: 8192,
          max_output_tokens: 0,
        },
        provider_options: {},
      },
      image_generation: {
        provider_id: 'openai',
        model: 'gpt-image-1',
        capability_override_enabled: false,
        capabilities: {
          vision: false,
          image_output: true,
          tool_calling: false,
          reasoning: false,
          embedding: false,
        },
        limits: {
          context_window: null,
          max_output_tokens: null,
        },
        provider_options: {},
      },
    },
    model_runtime_overrides: {},
  };

  it('resolves only catalog changes and reuses the template across model tabs', async () => {
    const initial = structuredClone(llmValue.providers);
    const hook = renderHook(useProviderCatalog, { initialProps: initial });
    await waitFor(() => expect(hook.result.current.loading).toBe(false));
    const edited = structuredClone(initial);
    edited.openai.api_key = 'different';
    edited.openai.base_url = 'https://example.invalid';
    hook.rerender(edited);
    await new Promise(resolve => setTimeout(resolve, 280));
    expect(configApi.resolveLLMProviderCatalog).toHaveBeenCalledTimes(1);
    edited.openai.provider_plan = 'another-plan';
    hook.rerender(structuredClone(edited));
    await waitFor(() => expect(configApi.resolveLLMProviderCatalog).toHaveBeenCalledTimes(2));
    const models = structuredClone(edited);
    models.openai.custom_models = ['custom-model'];
    hook.rerender(models);
    await waitFor(() => expect(configApi.resolveLLMProviderCatalog).toHaveBeenCalledTimes(3));
    hook.unmount();
    const reopened = renderHook(useProviderCatalog, { initialProps: models });
    expect(reopened.result.current.loading).toBe(false);
    expect(configApi.getLLMCustomProviderTemplate).toHaveBeenCalledTimes(1);
    expect(configApi.resolveLLMProviderCatalog).toHaveBeenCalledTimes(3);
  });

  it('refreshes the custom provider protocol while display-name edits stay local', async () => {
    const custom = { ...llmValue.providers.openai, provider_type: 'custom' as const, api_format: 'openai' as const };
    const providers: LLMConfig['providers'] = { work: custom };
    const hook = renderHook(useProviderCatalog, { initialProps: providers });
    await waitFor(() => expect(hook.result.current.loading).toBe(false));
    const renamed = { ...custom, display_name: 'Work account' };
    hook.rerender({ work: renamed });
    await new Promise(resolve => setTimeout(resolve, 280));
    expect(configApi.resolveLLMProviderCatalog).toHaveBeenCalledTimes(1);
    hook.rerender({ work: { ...renamed, api_format: 'anthropic' } });
    await waitFor(() => expect(configApi.resolveLLMProviderCatalog).toHaveBeenCalledTimes(2));
    expect(configApi.resolveLLMProviderCatalog).toHaveBeenLastCalledWith({
      providers: { work: { ...renamed, api_format: 'anthropic' } },
    });
  });

  it.each(['focus', 'online'])('rechecks the plugin catalog on reopen after an idle %s event', async event => {
    const hook = renderHook(useProviderCatalog, { initialProps: llmValue.providers });
    await waitFor(() => expect(hook.result.current.loading).toBe(false));
    hook.unmount();
    window.dispatchEvent(new Event(event));
    expect(configApi.resolveLLMProviderCatalog).toHaveBeenCalledTimes(1);

    const reopened = renderHook(useProviderCatalog, { initialProps: llmValue.providers });
    await waitFor(() => expect(reopened.result.current.loading).toBe(false));
    expect(configApi.resolveLLMProviderCatalog).toHaveBeenCalledTimes(2);
    expect(configApi.getLLMCustomProviderTemplate).toHaveBeenCalledTimes(1);
  });

  it('renders the configured builtin providers with local icons in the provider list', async () => {
    render(
      <LLMFormHarness initialValue={llmValue} quickMode={false} surface="settings" view="providers" showSectionIntro={false} />
    );

    const providerList = await screen.findByTestId('llm-provider-list-pane');

    expect(within(providerList).getByTestId('llm-provider-row-openai')).toHaveTextContent('OpenAI');
    expect(within(providerList).getByTestId('llm-provider-row-anthropic')).toHaveTextContent('Anthropic');
    expect(within(providerList).getByTestId('llm-provider-row-glm')).toHaveTextContent('Z.ai');
    expect(within(providerList).getByTestId('llm-provider-row-grok')).toHaveTextContent('xAI Grok');
    expect(within(providerList).getByTestId('llm-provider-icon-openai')).toBeInTheDocument();
    expect(within(providerList).getByTestId('llm-provider-icon-anthropic')).toBeInTheDocument();
    expect(within(providerList).getByTestId('llm-provider-icon-zai')).toBeInTheDocument();
    expect(within(providerList).getByTestId('llm-provider-icon-grok')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'llm.providerConfiguration.addProvider' })).toBeInTheDocument();
  });

  it('restores focus to the exact provider editor trigger on Escape', async () => {
    const user = userEvent.setup();
    render(
      <LLMFormHarness initialValue={llmValue} quickMode={false} surface="settings" view="providers" showSectionIntro={false} />
    );
    const row = await screen.findByTestId('llm-provider-row-anthropic');
    for (const trigger of [
      within(row).getByRole('button', { name: 'llm.providerConfiguration.editProvider' }),
      screen.getByRole('button', { name: 'llm.providerConfiguration.addProvider' }),
    ]) {
      await user.click(trigger);
      expect(await screen.findByRole('dialog')).toBeVisible();
      await user.keyboard('{Escape}');
      await waitFor(() => expect(trigger).toHaveFocus());
    }
  });

  it('guards edited connections on dismissal and template changes, keeping the chosen intent only', async () => {
    const user = userEvent.setup();
    render(<LLMFormHarness initialValue={llmValue} quickMode={false} surface="settings" view="providers" />);
    const trigger = await screen.findByRole('button', { name: 'llm.providerConfiguration.addProvider' });
    await user.click(trigger);
    const dialog = within(screen.getByRole('dialog'));
    const custom = dialog.getByRole('button', { name: 'llm.providerConfiguration.providerKinds.custom' });
    await user.click(custom);
    const name = dialog.getByLabelText('llm.fields.displayName');
    await user.clear(name);
    await user.type(name, 'Draft');
    await user.click(custom);
    expect(name).toHaveValue('Draft');
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('button', { name: 'controls.keepEditing' }));
    expect(name).toHaveValue('Draft');

    await user.click(dialog.getByRole('button', { name: 'Z.ai' }));
    await user.click(screen.getByRole('button', { name: 'controls.discard' }));
    expect(dialog.getByLabelText('llm.fields.displayName')).toHaveValue('Z.ai');
    await user.type(dialog.getByLabelText('llm.fields.apiKey'), 'local-test-value');
    await user.click(dialog.getByRole('button', { name: 'common.cancel' }));
    await user.click(screen.getByRole('button', { name: 'controls.discard' }));
    await waitFor(() => expect(trigger).toHaveFocus());
    await user.click(trigger);
    expect(screen.getByLabelText('llm.fields.apiKey')).toHaveValue('');
  });

  it('does not show provider type subtitles in the settings provider list', async () => {
    render(
      <LLMFormHarness initialValue={llmValue} quickMode={false} surface="settings" view="providers" showSectionIntro={false} />
    );

    const providerList = await screen.findByTestId('llm-provider-list-pane');
    const openAiRow = within(providerList).getByTestId('llm-provider-row-openai');

    expect(openAiRow).toHaveTextContent('OpenAI');
    expect(openAiRow.textContent?.match(/OpenAI/g) ?? []).toHaveLength(1);
  });

  it('normalizes custom providers when custom provider metadata is absent', () => {
    const registry = buildRegistryFromCatalog({ providers: [] }, {} as any);
    const customValue = structuredClone(llmValue);
    customValue.providers = {
      custom_proxy: {
        ...structuredClone(llmValue.providers.openai),
        provider_type: 'custom',
        display_name: 'Custom Proxy',
        custom_models: [],
        custom_default_model: 'manual-model',
        api_format: 'openai',
        model_metadata_overrides: {},
      },
    };
    customValue.selections.auxiliary = {
      ...structuredClone(llmValue.selections.auxiliary),
      provider_id: 'custom_proxy',
      model: 'manual-model',
    };
    customValue.selections.core = {
      ...structuredClone(llmValue.selections.core),
      provider_id: 'custom_proxy',
      model: 'manual-model',
    };
    customValue.selections.memory_summarizer = {
      ...structuredClone(llmValue.selections.memory_summarizer),
      provider_id: 'custom_proxy',
      model: 'manual-model',
    };

    const normalized = normalizeLLMConfig(customValue, registry);

    expect(normalized.selections.core.capabilities.tool_calling).toBe(true);
    expect(normalized.selections.core.capabilities.reasoning).toBe(true);
  });

  it('keeps chat plans out of background model assignments', async () => {
    const planValue = structuredClone(llmValue);
    planValue.providers.glm.provider_plan = 'codeplan';
    planValue.selections.core = {
      ...structuredClone(planValue.selections.core),
      provider_id: 'glm',
      model: 'glm-5',
    };
    planValue.selections.memory_summarizer = {
      ...structuredClone(planValue.selections.memory_summarizer),
      provider_id: 'glm',
      model: 'glm-5',
    };
    const catalog = await configApi.resolveLLMProviderCatalog({ providers: planValue.providers });
    const registry = buildRegistryFromCatalog(catalog, null);

    const normalized = normalizeLLMConfig(planValue, registry);

    expect(normalized.selections.core.provider_id).toBe('glm');
    expect(normalized.selections.memory_summarizer.provider_id).toBe('openai');
  });

  it('pins enabled providers above disabled providers in the settings provider list', async () => {
    render(
      <LLMFormHarness initialValue={llmValue} quickMode={false} surface="settings" view="providers" showSectionIntro={false} />
    );

    const providerList = await screen.findByTestId('llm-provider-list-pane');
    const openAiButton = within(providerList).getByTestId('llm-provider-row-openai');
    const zaiButton = within(providerList).getByTestId('llm-provider-row-glm');
    const anthropicButton = within(providerList).getByTestId('llm-provider-row-anthropic');

    expect(openAiButton).toBeTruthy();
    expect(zaiButton).toBeTruthy();
    expect(anthropicButton).toBeTruthy();
    expect(
      openAiButton!.compareDocumentPosition(anthropicButton!) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
    expect(
      zaiButton!.compareDocumentPosition(anthropicButton!) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
  });

  it('uses a switch control for provider enablement in the provider list', async () => {
    render(
      <LLMFormHarness initialValue={llmValue} quickMode />
    );

    const providerRow = await screen.findByTestId('llm-provider-row-openai');

    expect(within(providerRow).getByRole('switch', { name: 'llm.fields.enabled' })).toBeInTheDocument();
  });

  it('does not prefill default base url for inactive built-in providers', async () => {
    const user = userEvent.setup();
    const valueWithoutAnthropicBaseUrl = {
      ...llmValue,
      providers: {
        ...llmValue.providers,
        anthropic: {
          ...llmValue.providers.anthropic,
          services: {
            ...llmValue.providers.anthropic.services,
            chat: {
              ...llmValue.providers.anthropic.services.chat,
              base_url: '',
            },
          },
        },
      },
    };

    render(
      <LLMFormHarness initialValue={valueWithoutAnthropicBaseUrl} quickMode />
    );

    const providerRow = await screen.findByTestId('llm-provider-row-anthropic');
    await user.click(within(providerRow).getByRole('button', { name: 'llm.providerConfiguration.editProvider' }));
    const dialog = screen.getByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: /llm.providerConfiguration.serviceLabels.chat/ }));

    expect(within(dialog).getByLabelText('llm.providerConfiguration.serviceLabels.chat llm.fields.baseUrl')).toHaveValue('');
  });

  it('shows image generation connection fields in the provider editor', async () => {
    const user = userEvent.setup();

    render(
      <LLMFormHarness initialValue={llmValue} quickMode={false} surface="settings" view="providers" showSectionIntro={false} />
    );

    const providerRow = await screen.findByTestId('llm-provider-row-openai');
    await user.click(within(providerRow).getByRole('button', { name: 'llm.providerConfiguration.editProvider' }));
    const dialog = screen.getByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: /llm.providerConfiguration.serviceLabels.image_generation/ }));

    expect(within(dialog).getByLabelText('llm.providerConfiguration.serviceLabels.image_generation llm.fields.apiKey')).toBeInTheDocument();
    expect(within(dialog).getByLabelText('llm.providerConfiguration.serviceLabels.image_generation llm.fields.baseUrl')).toBeInTheDocument();
    expect(within(dialog).getByLabelText('llm.imageGenerationConnection.timeout')).toHaveValue(180);
  });

  it('keeps expanded service configuration visible when the service is disabled', async () => {
    const user = userEvent.setup();
    const valueWithDisabledEmbedding = {
      ...llmValue,
      providers: {
        ...llmValue.providers,
        openai: {
          ...llmValue.providers.openai,
          services: {
            ...llmValue.providers.openai.services,
            embedding: {
              ...llmValue.providers.openai.services.embedding,
              enabled: false,
            },
          },
        },
      },
    };

    render(
      <LLMFormHarness initialValue={valueWithDisabledEmbedding} quickMode={false} surface="settings" view="providers" showSectionIntro={false} />
    );

    const providerRow = await screen.findByTestId('llm-provider-row-openai');
    await user.click(within(providerRow).getByRole('button', { name: 'llm.providerConfiguration.editProvider' }));
    const dialog = screen.getByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: /llm.providerConfiguration.serviceLabels.embedding/ }));

    expect(within(dialog).getByRole('switch', { name: 'llm.providerConfiguration.serviceLabels.embedding' })).not.toBeChecked();
    expect(within(dialog).getByLabelText('llm.providerConfiguration.serviceLabels.embedding llm.fields.apiKey')).toBeInTheDocument();
    expect(within(dialog).getByLabelText('llm.providerConfiguration.serviceLabels.embedding llm.fields.baseUrl')).toBeInTheDocument();
    expect(within(dialog).getAllByText('Text Embedding 3 Small').length).toBeGreaterThan(0);
    expect(within(dialog).getByTestId('llm-provider-model-editor')).toBeInTheDocument();
  });

  it('keeps keyboard activation of the embedding switch independent from its disclosure', async () => {
    const user = userEvent.setup();
    render(<LLMFormHarness initialValue={llmValue} surface="settings" view="providers" showSectionIntro={false} />);

    await user.click(await screen.findByRole('button', { name: 'llm.providerConfiguration.addProvider' }));
    const dialog = within(screen.getByRole('dialog'));
    await user.click(dialog.getByRole('button', { name: 'llm.providerConfiguration.providerKinds.custom' }));
    const name = 'llm.providerConfiguration.serviceLabels.embedding';
    const toggle = dialog.getByRole('switch', { name });
    const disclosure = dialog.getByRole('button', { name: /serviceLabels.embedding/ });
    expect(toggle).not.toBeChecked();

    toggle.focus();
    await user.keyboard('[Space]');
    expect(toggle).toBeChecked();
    expect(toggle).toHaveFocus();
    expect(disclosure).toHaveAttribute('aria-expanded', 'true');
    expect(disclosure).not.toContainElement(toggle);
    expect(dialog.getByLabelText(`${name} llm.fields.apiKey`)).toBeVisible();

    await user.keyboard('[Enter]');
    expect(toggle).not.toBeChecked();
    expect(disclosure).toHaveAttribute('aria-expanded', 'true');

    disclosure.focus();
    await user.keyboard('[Enter]');
    expect(disclosure).toHaveAttribute('aria-expanded', 'false');
    expect(dialog.queryByLabelText(`${name} llm.fields.apiKey`)).not.toBeInTheDocument();
    await user.keyboard('[Space]');
    expect(disclosure).toHaveAttribute('aria-expanded', 'true');
    expect(toggle).not.toBeChecked();
  });

  it('shows provider-level connection defaults, inherited service placeholders, models, and test controls', async () => {
    const user = userEvent.setup();
    const inheritedConnectionValue = {
      ...llmValue,
      providers: {
        ...llmValue.providers,
        openai: {
          ...llmValue.providers.openai,
          services: {
            ...llmValue.providers.openai.services,
            chat: {
              ...llmValue.providers.openai.services.chat,
              api_key: '',
              base_url: '',
            },
          },
        },
      },
    };

    render(
      <LLMFormHarness initialValue={inheritedConnectionValue} quickMode={false} surface="settings" view="providers" showSectionIntro={false} />
    );

    const providerRow = await screen.findByTestId('llm-provider-row-openai');
    await user.click(within(providerRow).getByRole('button', { name: 'llm.providerConfiguration.editProvider' }));
    const dialog = screen.getByRole('dialog');

    const providerApiKeyField = within(dialog)
      .getAllByLabelText(/llm.fields.apiKey/)
      .find((field) => field.getAttribute('aria-label') === 'llm.fields.apiKey');
    const providerBaseUrlField = within(dialog)
      .getAllByLabelText(/llm.fields.baseUrl/)
      .find((field) => field.getAttribute('aria-label') === 'llm.fields.baseUrl');

    expect(providerApiKeyField).toHaveValue('sk-openai');
    expect(providerBaseUrlField).toHaveValue('https://api.openai.com/v1');
    expect(within(dialog).queryByLabelText('llm.providerConfiguration.serviceLabels.chat llm.fields.apiKey')).not.toBeInTheDocument();

    await user.click(within(dialog).getByRole('button', { name: /llm.providerConfiguration.serviceLabels.chat/ }));

    expect(providerApiKeyField).toHaveAttribute('type', 'password');
    const reveal = within(dialog).getAllByRole('button', { name: 'llm.providerConfiguration.showKey' })
      .find((button) => button.getAttribute('aria-controls') === providerApiKeyField?.id);
    if (!reveal) throw new Error('Missing the provider key visibility control');
    await user.click(reveal);
    expect(providerApiKeyField).toHaveAttribute('type', 'text');
    expect(within(dialog).getByLabelText('llm.providerConfiguration.serviceLabels.chat llm.fields.apiKey')).toHaveAttribute('type', 'password');
    expect(within(dialog).getByLabelText('llm.providerConfiguration.serviceLabels.chat llm.fields.apiKey')).toHaveAttribute(
      'placeholder',
      'llm.providerConfiguration.inheritApiKeyPlaceholder'
    );
    expect(within(dialog).getByLabelText('llm.providerConfiguration.serviceLabels.chat llm.fields.baseUrl')).toHaveAttribute(
      'placeholder',
      'llm.providerConfiguration.inheritBaseUrlPlaceholder'
    );
    expect(within(dialog).queryByText('llm.providerConfiguration.serviceLabels.tts')).not.toBeInTheDocument();
    expect(within(dialog).getByTestId('llm-provider-model-list-pane')).toBeInTheDocument();
    expect(within(dialog).getByTestId('llm-provider-model-editor')).toBeInTheDocument();

    const trigger = within(dialog).getByRole('button', { name: 'llm.actions.testConnection' });
    await user.click(trigger);
    const testPanel = screen.getByRole('dialog', { name: 'llm.providerConfiguration.testTitle' });
    const modelSelect = within(testPanel).getByLabelText('llm.providerConfiguration.testModelLabel');
    await user.click(modelSelect);
    expect(modelSelect).toHaveAttribute('aria-expanded', 'true');
    const modelPicker = screen.getByRole('dialog', { name: 'llm.providerConfiguration.testModelLabel' });
    expect(modelSelect).toHaveAttribute('aria-controls', modelPicker.id);
    expect(within(modelPicker).getAllByRole('button', { name: /GPT-/ })).toHaveLength(2);
    await user.keyboard('{Escape}');
    expect(modelSelect).toHaveAttribute('aria-expanded', 'false');
    expect(testPanel).toBeInTheDocument();

    await user.keyboard('{Escape}');
    expect(testPanel).not.toBeInTheDocument();
    expect(screen.getByRole('dialog')).toBe(dialog);
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    await waitFor(() => expect(trigger).toHaveFocus());

    await user.click(trigger);
    await user.click(document.documentElement);
    expect(screen.queryByRole('dialog', { name: 'llm.providerConfiguration.testTitle' })).not.toBeInTheDocument();
  });

  describe('draft connection checks in provider settings', () => {
    async function editChat() {
      const user = userEvent.setup();
      render(<LLMFormHarness initialValue={llmValue} quickMode={false} surface="settings" view="providers" />);
      const row = await screen.findByTestId('llm-provider-row-openai');
      const edit = within(row).getByRole('button', { name: 'llm.providerConfiguration.editProvider' });
      async function expandChat() {
        await user.click(edit);
        const editor = screen.getByRole('dialog');
        await user.click(within(editor).getByRole('button', { name: /llm.providerConfiguration.serviceLabels.chat/ }));
        return editor;
      }
      async function openTest() {
        await user.click(screen.getByRole('button', { name: 'llm.actions.testConnection' }));
        const panel = screen.getByRole('dialog', { name: 'llm.providerConfiguration.testTitle' });
        return within(panel).getByRole('button', { name: 'llm.actions.testConnection' });
      }
      const editor = await expandChat();
      return { user, editor, expandChat, openTest };
    }

    it('dismisses only the test on an outside click and preserves pending input and keyboard focus', async () => {
      const { user, editor, openTest } = await editChat();
      const input = within(editor).getByLabelText('llm.providerConfiguration.serviceLabels.chat llm.fields.modelManualEntry');
      await user.type(input, 'draft-id');
      const trigger = within(editor).getByRole('button', { name: 'llm.actions.testConnection' });
      await openTest();
      await user.click(document.documentElement);
      await waitFor(() => expect(trigger).toHaveFocus());
      expect(screen.getByRole('dialog')).toBe(editor);
      expect(input).toHaveValue('draft-id');

      await user.click(document.documentElement);
      const keep = await screen.findByRole('button', { name: 'controls.keepEditing' });
      await waitFor(() => expect(keep).toHaveFocus());
      await user.keyboard('{Escape}');
      await waitFor(() => expect(trigger).toHaveFocus());
      expect(input).toHaveValue('draft-id');
    });

    it('keeps long test errors scrollable from the keyboard with retry in the same panel', async () => {
      const details = 'rejected'.repeat(200);
      vi.mocked(configApi.testLLMProviderConnection).mockRejectedValueOnce(new Error(details));
      const { user, openTest } = await editChat();
      const submit = await openTest();
      await user.click(submit);
      const alert = await screen.findByRole('alert');
      expect(alert).toHaveTextContent(details);
      expect(alert).toHaveClass('wrap-anywhere');
      expect(alert.parentElement).toHaveClass('overflow-y-auto');
      const panel = screen.getByRole('dialog', { name: 'llm.providerConfiguration.testTitle' });
      expect(panel).toHaveClass('max-h-(--radix-popover-content-available-height)');
      submit.focus();
      await user.tab();
      expect(alert.parentElement).toHaveFocus();
      await user.click(submit);
      expect(await screen.findByRole('status')).toBeVisible();
      expect(screen.queryByRole('alert')).toBeNull();
    });

    it('keeps one pending check and its selected model across service collapse and expansion', async () => {
      type Result = Awaited<ReturnType<typeof configApi.testLLMProviderConnection>>;
      let finish!: (value: Result) => void;
      const pending = new Promise<Result>((resolve) => { finish = resolve; });
      vi.mocked(configApi.testLLMProviderConnection).mockReturnValueOnce(pending);
      const { user, editor, openTest } = await editChat();
      const chat = within(editor).getByRole('button', { name: /llm.providerConfiguration.serviceLabels.chat/ });
      const first = await openTest();
      const modelLabel = 'llm.providerConfiguration.testModelLabel';
      await user.click(screen.getByLabelText(modelLabel));
      const otherModel = screen.getByRole('button', { name: /GPT-(4.1 Mini|5.2)/, pressed: false });
      const selectedLabel = otherModel.textContent!;
      await user.click(otherModel);
      await user.click(first);
      await user.keyboard('{Escape}');
      await user.click(chat);
      expect(within(editor).queryByRole('button', { name: 'llm.actions.testConnection' })).toBeNull();
      await user.click(chat);
      const reopened = await openTest();
      expect(reopened).toBeDisabled();
      expect(screen.getByLabelText(modelLabel)).toHaveTextContent(selectedLabel);
      await user.click(reopened);
      expect(configApi.testLLMProviderConnection).toHaveBeenCalledTimes(1);
      await user.keyboard('{Escape}');
      await user.click(chat);
      await act(async () => {
        finish({ model: selectedLabel, latency_ms: 42, preview: 'ok' });
        await pending;
      });
      await user.click(chat);
      expect(await openTest()).toBeEnabled();
      expect(screen.getByRole('status')).toHaveTextContent('llm.providerConfiguration.testSuccess');
    });

    it('ignores late test results after editing the draft and starting another check', async () => {
      type Result = Awaited<ReturnType<typeof configApi.testLLMProviderConnection>>;
      let finish!: (value: Result) => void;
      const pending = new Promise<Result>((resolve) => { finish = resolve; });
      vi.mocked(configApi.testLLMProviderConnection)
        .mockReturnValueOnce(pending)
        .mockRejectedValueOnce(new Error('Current draft failed'));
      const { user, editor, openTest } = await editChat();
      const first = await openTest();
      await user.click(first);
      expect(first).toBeDisabled();
      await user.keyboard('{Escape}');
      const url = within(editor).getByLabelText('llm.providerConfiguration.serviceLabels.chat llm.fields.baseUrl');
      await user.clear(url);
      await user.type(url, 'https://test.example/v1');
      const second = await openTest();
      expect(second).toBeEnabled();
      await user.click(second);
      expect(await screen.findByText('Current draft failed')).toBeVisible();
      await act(async () => {
        finish({ model: 'obsolete-response', latency_ms: 150, preview: 'late' });
        await pending;
      });
      expect(screen.getByText('Current draft failed')).toBeVisible();
      expect(configApi.testLLMProviderConnection).toHaveBeenCalledTimes(2);
      await user.keyboard('{Escape}');
      await user.clear(within(editor).getByLabelText('llm.providerConfiguration.serviceLabels.chat llm.fields.apiKey'));
      await openTest();
      expect(screen.queryByText('Current draft failed')).toBeNull();
      expect(screen.queryByText('llm.providerConfiguration.testSuccess')).toBeNull();
    });

    it('invalidates results on model change and on reopening the same provider', async () => {
      const { user, expandChat, openTest } = await editChat();
      const submit = await openTest();
      await user.click(submit);
      expect(await screen.findByText('llm.providerConfiguration.testSuccess')).toBeVisible();
      await user.click(screen.getByLabelText('llm.providerConfiguration.testModelLabel'));
      await user.click(screen.getByRole('button', { name: /GPT-(4.1 Mini|5.2)/, pressed: false }));
      expect(screen.queryByText('llm.providerConfiguration.testSuccess')).toBeNull();
      await user.click(submit);
      expect(await screen.findByText('llm.providerConfiguration.testSuccess')).toBeVisible();
      await user.keyboard('{Escape}{Escape}');
      await expandChat();
      await openTest();
      expect(screen.queryByText('llm.providerConfiguration.testSuccess')).toBeNull();
    });
  });

  it('refreshes service model content after switching provider templates in the add dialog', async () => {
    const user = userEvent.setup();

    render(
      <LLMFormHarness initialValue={llmValue} quickMode={false} surface="settings" view="providers" showSectionIntro={false} />
    );

    await user.click(await screen.findByRole('button', { name: 'llm.providerConfiguration.addProvider' }));
    const dialog = screen.getByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Z.ai' }));
    await user.click(within(dialog).getByRole('button', { name: /llm.providerConfiguration.serviceLabels.chat/ }));

    const providerBaseUrlField = within(dialog)
      .getAllByLabelText(/llm.fields.baseUrl/)
      .find((field) => field.getAttribute('aria-label') === 'llm.fields.baseUrl');

    expect(providerBaseUrlField).toHaveValue('https://open.bigmodel.cn/api/paas/v4');
    expect(within(dialog).getByLabelText('llm.providerConfiguration.serviceLabels.chat llm.fields.baseUrl')).toHaveAttribute(
      'placeholder',
      'llm.providerConfiguration.inheritBaseUrlPlaceholder'
    );
    expect(within(dialog).getAllByText('GLM-5').length).toBeGreaterThan(0);
    expect(within(dialog).queryByText('GPT-5')).not.toBeInTheDocument();
  });

  it('defaults image generation to disabled when adding a template provider', async () => {
    const user = userEvent.setup();

    render(
      <LLMFormHarness initialValue={llmValue} quickMode={false} surface="settings" view="providers" showSectionIntro={false} />
    );

    await user.click(await screen.findByRole('button', { name: 'llm.providerConfiguration.addProvider' }));
    const dialog = screen.getByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'OpenAI' }));

    expect(within(dialog).getByRole('switch', { name: 'llm.providerConfiguration.serviceLabels.chat' })).toBeChecked();
    expect(within(dialog).getByRole('switch', { name: 'llm.providerConfiguration.serviceLabels.embedding' })).toBeChecked();
    expect(within(dialog).getByRole('switch', { name: 'llm.providerConfiguration.serviceLabels.image_generation' })).not.toBeChecked();
  });

  it('renders fetched draft models immediately after discover succeeds', async () => {
    const user = userEvent.setup();

    render(
      <LLMFormHarness initialValue={llmValue} quickMode={false} surface="settings" view="providers" showSectionIntro={false} />
    );

    await user.click(await screen.findByRole('button', { name: 'llm.providerConfiguration.addProvider' }));
    const dialog = screen.getByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'llm.providerConfiguration.providerKinds.custom' }));
    await user.click(within(dialog).getByRole('button', { name: 'llm.actions.fetchModels' }));

    await waitFor(() => {
      expect(within(dialog).getByRole('button', { name: /fetched-model-1/ })).toBeInTheDocument();
      expect(within(dialog).getByRole('button', { name: /fetched-model-2/ })).toBeInTheDocument();
    });
  });

  it('adds only confirmed model IDs from the embedding service discovery', async () => {
    const user = userEvent.setup();
    render(<LLMFormHarness initialValue={llmValue} surface="settings" view="providers" showSectionIntro={false} />);
    await user.click(await screen.findByRole('button', { name: 'llm.providerConfiguration.addProvider' }));
    const dialog = within(screen.getByRole('dialog'));
    await user.click(dialog.getByRole('button', { name: 'OpenAI' }));
    await user.click(dialog.getByRole('button', { name: /llm.providerConfiguration.serviceLabels.embedding/ }));
    const fetchButtons = dialog.getAllByRole('button', { name: 'llm.actions.fetchModels' });
    await user.click(fetchButtons[fetchButtons.length - 1]);
    expect(configApi.discoverLLMProviderModels).toHaveBeenLastCalledWith(expect.objectContaining({
      service: 'embedding', provider_id: '__draft_preview__openai',
      provider: expect.objectContaining({ provider_type: 'openai' }),
    }), expect.any(AbortSignal));
    const confirm = await dialog.findByRole('button', { name: 'llm.providerConfiguration.addDiscovered' });
    expect(confirm).toBeDisabled();
    await user.click(dialog.getByRole('button', { name: 'fetched-model-2' }));
    await user.click(confirm);
    expect(await dialog.findByRole('button', { name: /fetched-model-2/ })).toBeInTheDocument();
    expect(dialog.queryByText('fetched-model-1')).not.toBeInTheDocument();
  });

  it('keeps a late discovery result out of the next provider draft', async () => {
    type Discovery = Awaited<ReturnType<typeof configApi.discoverLLMProviderModels>>;
    let finish!: (result: Discovery) => void;
    const pending = new Promise<Discovery>((resolve) => { finish = resolve; });
    vi.mocked(configApi.discoverLLMProviderModels).mockReturnValueOnce(pending);
    const user = userEvent.setup();
    render(<LLMFormHarness initialValue={llmValue} surface="settings" view="providers" showSectionIntro={false} />);

    await user.click(await screen.findByRole('button', { name: 'llm.providerConfiguration.addProvider' }));
    const dialog = within(screen.getByRole('dialog'));
    await user.click(dialog.getByRole('button', { name: 'llm.providerConfiguration.providerKinds.custom' }));
    await user.click(dialog.getByRole('button', { name: 'llm.actions.fetchModels' }));
    const signal = vi.mocked(configApi.discoverLLMProviderModels).mock.lastCall?.[1];
    expect(signal?.aborted).toBe(false);
    await user.click(dialog.getByRole('button', { name: 'Z.ai' }));
    expect(signal?.aborted).toBe(true);
    await user.click(dialog.getByRole('button', { name: /llm.providerConfiguration.serviceLabels.chat/ }));
    await act(async () => {
      finish({ models: ['previous-draft-only'], default_model: 'previous-draft-only' });
      await pending;
    });

    expect(dialog.getAllByText('GLM-5').length).toBeGreaterThan(0);
    expect(dialog.queryAllByText('previous-draft-only')).toHaveLength(0);
  });

  it('previews inferred vendor for draft models before the provider is saved', async () => {
    const user = userEvent.setup();

    render(
      <LLMFormHarness initialValue={llmValue} quickMode={false} surface="settings" view="providers" showSectionIntro={false} />
    );

    await user.click(await screen.findByRole('button', { name: 'llm.providerConfiguration.addProvider' }));
    const dialog = screen.getByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'llm.providerConfiguration.providerKinds.custom' }));

    const customModelsField = within(dialog).getByLabelText('llm.providerConfiguration.serviceLabels.chat llm.fields.modelManualEntry');
    await user.type(customModelsField, 'claude-sonnet-4-6');
    await user.click(within(dialog).getByRole('button', { name: 'llm.actions.addModel' }));

    await waitFor(() => {
      expect(within(dialog).getByLabelText('llm.modelFields.vendor')).toHaveTextContent('llm.modelFields.vendorOptions.anthropic');
    });
  });

  it('keeps a saved chat ID outside the current menu until the user explicitly changes it', async () => {
    const user = userEvent.setup();
    const saved = structuredClone(llmValue);
    saved.selections.core.provider_id = 'openai';
    saved.selections.core.model = 'gpt-4o';
    const config = buildRegistryFromCatalog(await configApi.getLLMProviderCatalog(), null);
    const normalized = normalizeLLMConfig(saved, config);
    expect(normalized.selections.core).toMatchObject(saved.selections.core);
    render(<LLMFormHarness initialValue={saved} quickMode />);
    const card = await screen.findByTestId('llm-scenario-core');
    expect(await within(card).findByRole('alert')).toHaveTextContent('llm.warnings.retirement');
    const select = within(card).getByLabelText('llm.fields.model');
    expect(select).toHaveTextContent('gpt-4o');
    await user.click(select);
    await user.click(screen.getByRole('button', { name: 'GPT-5.2' }));
    await waitFor(() => expect(within(card).queryByText('llm.warnings.retirement')).not.toBeInTheDocument());
    expect(select).toHaveTextContent('GPT-5.2');
  });

  it('scopes retirement and redirect notices to exact model IDs, hosts, plans and provider types', () => {
    const registry = buildRegistryFromCatalog({ providers: [{
      id: 'minimax', default_base_url: 'https://api.minimaxi.com/v1',
      chat_model_notices: [
        { models: ['MiniMax-M2.7'], hosts: ['api.minimaxi.com'], provider_plan: null,
          kind: 'retirement', replacement: 'MiniMax-M3.1-Flash', shutdown_date: '2026-11-18' },
        { models: ['MiniMax-M2.7'], hosts: ['api.minimaxi.com'], provider_plan: 'tokenplan',
          kind: 'redirect', replacement: 'MiniMax-M3.1-Flash', shutdown_date: null },
      ],
    }] }, null);
    const provider = structuredClone(llmValue.providers.openai);
    provider.provider_type = 'minimax';
    provider.base_url = '';
    provider.services.chat.base_url = '  ';
    const props = { registry, provider, model: 'MiniMax-M2.7' };
    const { rerender } = render(<ChatModelNotice {...props} />);
    expect(screen.getByRole('alert')).toHaveTextContent('llm.warnings.retirement');
    rerender(<ChatModelNotice {...props} provider={{ ...provider, provider_plan: 'tokenplan' }} />);
    expect(screen.getByRole('alert')).toHaveTextContent('llm.warnings.redirect');
    rerender(<ChatModelNotice {...props} model="MiniMax-M2.7-special" />);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    rerender(<ChatModelNotice {...props} provider={{ ...provider, provider_type: 'custom' }} />);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    provider.base_url = 'https://api.minimaxi.com/v1';
    provider.services.chat.base_url = 'https://api.minimaxi.com.proxy.invalid/v1';
    rerender(<ChatModelNotice {...props} />);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('lets user switch the core scenario model and shows vision warning', async () => {
    const user = userEvent.setup();

    render(
      <LLMFormHarness initialValue={llmValue} quickMode />
    );

    const coreCard = await screen.findByTestId('llm-scenario-core');
    const providerSelect = within(coreCard).getByLabelText('llm.fields.provider');

    await user.click(providerSelect);
    await user.click(screen.getByRole('button', { name: 'Z.ai' }));

    await waitFor(() => {
      expect(within(coreCard).getByLabelText('llm.fields.model')).toHaveTextContent('GLM-5');
    });
    expect(screen.getByText('llm.warnings.coreVisionMissing')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('llm.warnings.coreVisionMissing');
  });

  it('shows a memory summarizer tab in settings and lets users unlock dedicated config', async () => {
    const user = userEvent.setup();

    render(
      <LLMFormHarness initialValue={llmValue} quickMode={false} surface="settings" view="models" showSectionIntro={false} />
    );

    await user.click(await screen.findByRole('tab', { name: 'llm.scenarios.memory_summarizer.title' }));

    const scenarioCard = await screen.findByTestId('llm-scenario-memory_summarizer');
    const inheritCheckbox = within(scenarioCard).getByRole('checkbox', {
      name: 'llm.scenarios.memory_summarizer.inheritLabel',
    });
    const providerSelect = within(scenarioCard).getByLabelText('llm.fields.provider');

    expect(inheritCheckbox).toBeChecked();
    expect(providerSelect).toBeDisabled();

    await user.click(inheritCheckbox);

    expect(providerSelect).not.toBeDisabled();
  });

  it('shows a memory summarizer tab for expert onboarding model selection', async () => {
    render(
      <LLMFormHarness initialValue={llmValue} quickMode={false} view="models" showSectionIntro={false} />
    );

    expect(
      await screen.findByRole('tab', { name: 'llm.scenarios.memory_summarizer.title' })
    ).toBeInTheDocument();
  });

  it('keeps the memory summarizer tab hidden for quick onboarding model selection', async () => {
    render(
      <LLMFormHarness initialValue={llmValue} quickMode view="models" showSectionIntro={false} />
    );

    await screen.findByTestId('llm-scenario-core');

    expect(screen.queryByRole('tab', { name: 'llm.scenarios.memory_summarizer.title' })).not.toBeInTheDocument();
  });

  it('uses an off local mode selector for reranker model selection', async () => {
    const user = userEvent.setup();

    const rerankerModels = [
      {
        id: 'bge-reranker-v2',
        label: 'BGE Reranker v2',
        repo: 'BAAI/bge-reranker-v2-m3',
        max_tokens: 512,
        size_mb: 438,
        languages: ['zh', 'en'],
        recommended: true,
        description: 'Managed local reranker model.',
        downloaded: false,
        download_in_progress: false,
        download: null,
        variants: [],
        default_variant: null,
      },
    ];

    const RerankerPanelHarness = () => {
      const [config, setConfig] = React.useState({ enabled: false, managed_model_id: null as string | null, variant: null as string | null });

      return (
        <LLMRerankerModelPanel onRerankerCancel={vi.fn()} canCancelReranker={false}
          crossEncoderConfig={config}
          onCrossEncoderConfigChange={(updater) => setConfig((current) => {
            const next = { ...current };
            updater(next);
            return next;
          })}
          rerankerModels={rerankerModels}
          rerankerDownloadingId={null}
          rerankerDownloadProgress={null}
          rerankerDownloadError={null}
          onRerankerDownload={vi.fn()}
          onRerankerDelete={vi.fn()}
          onRefreshModels={vi.fn()}
        />
      );
    };

    render(<RerankerPanelHarness />);

    expect(screen.queryByLabelText('settings.memory.fields.reranker_model.label')).not.toBeInTheDocument();

    await user.click(screen.getByLabelText('settings.memory.fields.reranker_mode.label'));
    expect(screen.queryByRole('button', { name: 'settings.options.remote' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'settings.options.local' }));

    expect(screen.getByLabelText('settings.memory.fields.reranker_model.label')).toBeInTheDocument();
  });

  it('keeps the memory summarizer selection synced to core while inheritance is enabled', async () => {
    const user = userEvent.setup();

    render(
      <LLMFormHarness initialValue={llmValue} quickMode={false} surface="settings" view="models" showSectionIntro={false} />
    );

    const coreCard = await screen.findByTestId('llm-scenario-core');
    const coreProviderSelect = within(coreCard).getByLabelText('llm.fields.provider');

    await user.click(coreProviderSelect);
    await user.click(screen.getByRole('button', { name: 'Z.ai' }));

    await user.click(await screen.findByRole('tab', { name: 'llm.scenarios.memory_summarizer.title' }));

    const summaryCard = await screen.findByTestId('llm-scenario-memory_summarizer');
    const summaryProviderSelect = within(summaryCard).getByLabelText('llm.fields.provider');

    await waitFor(() => {
      expect(summaryProviderSelect).toHaveTextContent('Z.ai');
    });
    expect(summaryProviderSelect).toBeDisabled();
  });

  it('hides the core vision warning for custom models with vision metadata overrides', async () => {
    const customValue: LLMConfig = {
      ...structuredClone(llmValue),
      providers: {
        ...structuredClone(llmValue.providers),
        custom_proxy: {
          enabled: true,
          provider_type: 'custom',
          display_name: 'Proxy',
          services: {
            chat: { enabled: true, api_key: 'sk-proxy', base_url: 'https://proxy.example.com/v1' },
            embedding: { enabled: false, api_key: '', base_url: 'https://proxy.example.com/v1' },
            image_generation: { enabled: false, api_key: '', base_url: 'https://proxy.example.com/v1', timeout: 180, native_protocol: null },
            asr: { enabled: false, model: null, timeout: 90 },
            tts: { enabled: false, api_key: '', base_url: 'https://proxy.example.com/v1', protocol: 'openai' as const },
          },
          api_format: 'openai',
          custom_models: ['foo-vision'],
          custom_default_model: 'foo-vision',
          model_metadata_overrides: {
            'foo-vision': {
              capabilities: {
                vision: true,
              },
            },
          },
        },
      },
      selections: {
        ...structuredClone(llmValue.selections),
        core: {
          ...structuredClone(llmValue.selections.core),
          provider_id: 'custom_proxy',
          model: 'foo-vision',
          capabilities: {
            ...structuredClone(llmValue.selections.core.capabilities),
            vision: false,
          },
        },
      },
    };

    render(
      <LLMFormHarness initialValue={customValue} quickMode={false} surface="settings" view="models" showSectionIntro={false} />
    );

    await screen.findByTestId('llm-scenario-core');

    await waitFor(() => {
      expect(screen.queryByText('llm.warnings.coreVisionMissing')).not.toBeInTheDocument();
    });
  });

  it('respects vision overrides for custom models whose ids include provider prefixes', async () => {
    const customValue: LLMConfig = {
      ...structuredClone(llmValue),
      providers: {
        ...structuredClone(llmValue.providers),
        custom_proxy: {
          enabled: true,
          provider_type: 'custom',
          display_name: 'Zen',
          services: {
            chat: { enabled: true, api_key: 'sk-zen', base_url: 'https://proxy.example.com/v1' },
            embedding: { enabled: false, api_key: '', base_url: 'https://proxy.example.com/v1' },
            image_generation: { enabled: false, api_key: '', base_url: 'https://proxy.example.com/v1', timeout: 180, native_protocol: null },
            asr: { enabled: false, model: null, timeout: 90 },
            tts: { enabled: false, api_key: '', base_url: 'https://proxy.example.com/v1', protocol: 'openai' as const },
          },
          api_format: 'openai',
          custom_models: ['openai/gpt-5.2'],
          custom_default_model: 'openai/gpt-5.2',
          model_metadata_overrides: {
            'openai/gpt-5.2': {
              capabilities: {
                vision: true,
              },
            },
          },
        },
      },
      selections: {
        ...structuredClone(llmValue.selections),
        core: {
          ...structuredClone(llmValue.selections.core),
          provider_id: 'custom_proxy',
          model: 'openai/gpt-5.2',
          capabilities: {
            ...structuredClone(llmValue.selections.core.capabilities),
            vision: false,
          },
        },
      },
    };

    render(
      <LLMFormHarness initialValue={customValue} quickMode={false} surface="settings" view="all" showSectionIntro={false} />
    );

    const coreCard = await screen.findByTestId('llm-scenario-core');
    await waitFor(() => {
      expect(within(coreCard).getByLabelText('llm.fields.model')).toHaveTextContent('openai/gpt-5.2');
    });
    expect(screen.queryByText('llm.warnings.coreVisionMissing')).not.toBeInTheDocument();
  });

  it('sorts model options alphabetically in the scenario model menu', async () => {
    const user = userEvent.setup();

    render(
      <LLMFormHarness initialValue={llmValue} quickMode={false} surface="settings" view="models" showSectionIntro={false} />
    );

    const coreCard = await screen.findByTestId('llm-scenario-core');
    await user.click(within(coreCard).getByLabelText('llm.fields.model'));

    const menu = document.querySelector('[data-select-field-menu]');
    expect(menu).toBeTruthy();

    const firstModelButton = within(menu as HTMLElement).getByRole('button', { name: 'GPT-4.1 Mini' });
    const secondModelButton = within(menu as HTMLElement).getByRole('button', { name: 'GPT-5.2' });

    expect(
      firstModelButton.compareDocumentPosition(secondModelButton) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
  });

  it('shows a search box for model menus with more than ten options and filters the list', async () => {
    const user = userEvent.setup();
    const manyModels = [
      'zeta-model',
      'alpha-model',
      'lambda-model',
      'beta-model',
      'omega-model',
      'delta-model',
      'sigma-model',
      'theta-model',
      'eta-model',
      'gamma-model',
      'kappa-model',
    ].map((id) => ({
      id,
      label: id,
      source: 'builtin' as const,
      hidden: false,
      preferred: false,
      capabilities: {
        vision: true,
        image_output: false,
        tool_calling: true,
        reasoning: true,
        embedding: false,
      },
      limits: {
        context_window: 128000,
        max_output_tokens: 32000,
      },
      input_modalities: ['text', 'image'],
      output_modalities: ['text'],
      provider_options_example: {},
    }));

    const manyModelCatalog = {
      providers: [
        {
          id: 'openai',
          provider_type: 'openai',
          source: 'builtin',
          display_name: 'OpenAI',
          description: 'General purpose',
        chat_model_notices: [{
          models: ['gpt-4o'], hosts: ['api.openai.com'], provider_plan: null, kind: 'retirement',
          replacement: 'gpt-6-luna', shutdown_date: '2027-01-14',
        }],
          icon: 'openai',
          default_model: 'alpha-model',
          default_classify_model: 'alpha-model',
          default_base_url: 'https://api.openai.com/v1',
          resolved_chat_models: manyModels,
          resolved_embedding_models: [],
          fields: {
            api_key: { visible: true, required: true },
            base_url: { visible: true, required: false },
          },
        },
      ],
    };
    const resolveCatalogMock = vi.mocked(configApi.resolveLLMProviderCatalog);
    const templateMock = vi.mocked(configApi.getLLMCustomProviderTemplate);
    const defaultResolveCatalogImplementation = resolveCatalogMock.getMockImplementation();
    const defaultTemplateImplementation = templateMock.getMockImplementation();
    resolveCatalogMock.mockImplementation(async () => manyModelCatalog as any);
    templateMock.mockImplementation(async () => ({
      template: {
        enabled: true,
        display_name: 'Custom Provider',
        fields: {
          custom_name: { visible: true, required: true },
          api_format: { visible: true, required: true, options: ['openai', 'anthropic'] },
          model: { visible: true, required: true },
          api_key: { visible: true, required: true },
          base_url: { visible: true, required: false },
        },
        capabilities: {
          vision: false,
          image_output: false,
          tool_calling: true,
          reasoning: true,
          embedding: false,
        },
        limits: {
          context_window: null,
          max_output_tokens: null,
        },
        provider_options_example: {},
      },
      defaults: {
        enabled: true,
        provider_type: 'custom',
        display_name: '',
        services: {
          chat: { enabled: true, api_key: '', base_url: '' },
          embedding: { enabled: false, api_key: '', base_url: '' },
          image_generation: { enabled: false, api_key: '', base_url: '', timeout: 180, native_protocol: null },
          asr: { enabled: false, model: null, timeout: 90 },
          tts: { enabled: false, api_key: '', base_url: '', protocol: 'openai' as const },
        },
        api_format: 'openai',
        custom_models: [],
        custom_default_model: '',
        model_metadata_overrides: {},
      },
    }) as any);

    const manyModelValue: LLMConfig = {
      providers: {
        openai: {
          enabled: true,
          provider_type: 'openai',
          display_name: 'OpenAI',
          services: {
            chat: { enabled: true, api_key: 'sk-openai', base_url: 'https://api.openai.com/v1' },
            embedding: { enabled: false, api_key: '', base_url: 'https://api.openai.com/v1' },
            image_generation: { enabled: false, api_key: '', base_url: 'https://api.openai.com/v1', timeout: 180, native_protocol: null },
            asr: { enabled: false, model: null, timeout: 90 },
            tts: { enabled: false, api_key: '', base_url: 'https://api.openai.com/v1', protocol: 'openai' as const },
          },
        },
      },
      selections: {
        auxiliary: {
          provider_id: 'openai',
          model: 'alpha-model',
          capability_override_enabled: false,
          capabilities: {
            vision: true,
            image_output: false,
            tool_calling: true,
            reasoning: true,
            embedding: false,
          },
          limits: {
            context_window: 128000,
            max_output_tokens: 32000,
          },
          provider_options: {},
        },
        core: {
          provider_id: 'openai',
          model: 'alpha-model',
          capability_override_enabled: false,
          capabilities: {
            vision: true,
            image_output: false,
            tool_calling: true,
            reasoning: true,
            embedding: false,
          },
          limits: {
            context_window: 128000,
            max_output_tokens: 32000,
          },
          provider_options: {},
        },
      },
      model_runtime_overrides: {},
    } as unknown as LLMConfig;

    try {
      render(
        <LLMFormHarness initialValue={manyModelValue} quickMode={false} surface="settings" view="models" showSectionIntro={false} />
      );

      const coreCard = await screen.findByTestId('llm-scenario-core');
      await user.click(within(coreCard).getByLabelText('llm.fields.model'));

      const searchInput = screen.getByPlaceholderText('llm.modelSelection.searchPlaceholder');
      expect(searchInput).toBeInTheDocument();

      await user.type(searchInput, 'omega');

      const menu = document.querySelector('[data-select-field-menu]');
      expect(menu).toBeTruthy();
      await waitFor(() => {
        expect(within(menu as HTMLElement).getByRole('button', { name: 'omega-model' })).toBeInTheDocument();
        expect(within(menu as HTMLElement).queryByRole('button', { name: 'alpha-model' })).not.toBeInTheDocument();
      });
    } finally {
      if (defaultResolveCatalogImplementation) {
        resolveCatalogMock.mockImplementation(defaultResolveCatalogImplementation);
      }
      if (defaultTemplateImplementation) {
        templateMock.mockImplementation(defaultTemplateImplementation);
      }
    }
  });

  it('keeps unlisted embedding IDs and changes model, account and dimension in one edit', async () => {
    const user = userEvent.setup();
    const value = structuredClone(llmValue);
    Object.assign(value.selections.embedding, { model: 'custom-vec', embedding_dimension: 768 });
    const registry = buildRegistryFromCatalog(await configApi.resolveLLMProviderCatalog({ providers: value.providers }), null);
    expect(normalizeLLMConfig(value, registry).selections.embedding).toMatchObject({
      provider_id: 'openai', model: 'custom-vec', embedding_dimension: 768,
    });
    const onChange = vi.fn();
    render(<LLMForm surface="settings" view="models" initialScenario="embedding" value={value} onChange={onChange} />);
    const card = await screen.findByTestId('llm-scenario-embedding');
    expect(within(card).getByText('llm.modelSelection.savedEmbeddingMissing')).toBeInTheDocument();
    await user.click(within(card).getByLabelText('llm.fields.model'));
    onChange.mockClear();
    await user.click(screen.getByRole('button', { name: /Embedding-3 \(Z.ai\)/ }));
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange.mock.calls[0][0].selections.embedding).toMatchObject({
      provider_id: 'glm', model: 'embedding-3', embedding_dimension: 1024,
    });
  });

  it('asks for confirmation before changing embedding dimension on the settings surface', async () => {
    const user = userEvent.setup();
    const controlledValue = {
      ...llmValue,
      selections: {
        ...llmValue.selections,
        embedding: {
          provider_id: 'openai',
          model: 'text-embedding-3-small',
          embedding_dimension: 1536,
          capability_override_enabled: false,
          capabilities: {
            vision: false,
            image_output: false,
            tool_calling: false,
            reasoning: false,
            embedding: true,
          },
          limits: {
            context_window: null,
            max_output_tokens: null,
          },
          provider_options: {},
        },
      },
    } as unknown as LLMConfig;
    const onChange = vi.fn();

    render(
      <LLMForm
        quickMode={false}
        surface="settings"
        view="models"
        showSectionIntro={false}
        value={controlledValue}
        onChange={onChange}
      />
    );

    await user.click(await screen.findByRole('tab', { name: 'llm.scenarios.embedding.title' }));
    const embeddingCard = await screen.findByTestId('llm-scenario-embedding');
    const dimensionField = within(embeddingCard).getByLabelText('llm.fields.embeddingDimension');
    onChange.mockClear();

    await user.click(dimensionField);
    await user.click(screen.getByRole('button', { name: '512' }));

    expect(await screen.findByText('llm.embeddingDimensionConfirm.title')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'llm.embeddingDimensionConfirm.cancel' }));
    const latestAfterCancel = onChange.mock.calls[onChange.mock.calls.length - 1]?.[0] ?? controlledValue;
    expect(latestAfterCancel.selections.embedding.embedding_dimension).toBe(1536);

    await user.click(dimensionField);
    await user.click(screen.getByRole('button', { name: '512' }));
    await user.click(screen.getByRole('button', { name: 'llm.embeddingDimensionConfirm.confirm' }));

    await waitFor(() => {
      const latest = onChange.mock.calls[onChange.mock.calls.length - 1]?.[0];
      expect(latest.selections.embedding.embedding_dimension).toBe(512);
    });
  });

  it('opens the embedding tab directly and keeps activation explicit', async () => {
    const onMode = vi.fn();
    render(<LLMFormHarness initialValue={llmValue} surface="settings" view="models" initialScenario="embedding"
      embeddingConfig={DEFAULT_SYSTEM_CONFIG.memory.embedding} onEmbeddingConfigChange={onMode} />);
    expect(await screen.findByRole('tab', { name: 'llm.scenarios.embedding.title' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByText('llm.scenarios.embedding.offHint')).toBeInTheDocument();
    expect(onMode).not.toHaveBeenCalled();
  });

  it('includes override-promoted embedding models in the embedding selection list', async () => {
    const user = userEvent.setup();
    const controlledValue = {
      ...llmValue,
      providers: {
        ...llmValue.providers,
        openai: {
          ...llmValue.providers.openai,
          model_metadata_overrides: {
            'gpt-5.2': {
              label: 'GPT-5.2 Vector',
              capabilities: {
                embedding: true,
              },
            },
          },
        },
      },
      selections: {
        ...llmValue.selections,
        embedding: {
          provider_id: 'openai',
          model: 'gpt-5.2',
          embedding_dimension: null,
          capability_override_enabled: false,
          capabilities: {
            vision: false,
            image_output: false,
            tool_calling: false,
            reasoning: false,
            embedding: true,
          },
          limits: {
            context_window: null,
            max_output_tokens: null,
          },
          provider_options: {},
        },
      },
    } as unknown as LLMConfig;

    render(
      <LLMForm
        quickMode={false}
        surface="settings"
        view="models"
        showSectionIntro={false}
        value={controlledValue}
        onChange={vi.fn()}
      />
    );

    await user.click(await screen.findByRole('tab', { name: 'llm.scenarios.embedding.title' }));
    const embeddingCard = await screen.findByTestId('llm-scenario-embedding');
    expect(within(embeddingCard).getByLabelText('llm.fields.model')).toHaveTextContent('GPT-5.2 Vector (OpenAI)');
  });

  it('stores max concurrency as a shared runtime override for the selected model', async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    const controlledValue = {
      ...llmValue,
      model_runtime_overrides: {},
    } as unknown as LLMConfig;

    render(
      <LLMForm
        quickMode={false}
        surface="settings"
        view="models"
        showSectionIntro={false}
        value={controlledValue}
        onChange={onChange}
      />
    );

    const coreCard = await screen.findByTestId('llm-scenario-core');

    await user.click(within(coreCard).getByRole('button', { name: 'llm.showAdvanced' }));

    const maxConcurrencyField = within(coreCard).getByLabelText('llm.fields.maxConcurrency');
    fireEvent.change(maxConcurrencyField, { target: { value: '9' } });

    await waitFor(() => {
      const savedOverrides = onChange.mock.calls.flatMap(([nextValue]) =>
        Object.entries(nextValue?.model_runtime_overrides ?? {})
      );
      expect(savedOverrides).toContainEqual([
        'openai::openai::api::api.openai.com::gpt-5.2::chat',
        { max_concurrency: 9 },
      ]);
    });
  });

  it('does not auto-select a provider or model when onboarding starts with all providers disabled', async () => {
    const onChange = vi.fn();
    const blankValue = {
      providers: {},
      selections: {
        auxiliary: {
          provider_id: '',
          model: '',
          capability_override_enabled: false,
          capabilities: {
            vision: false,
            image_output: false,
            tool_calling: true,
            reasoning: true,
            embedding: false,
          },
          limits: {
            context_window: null,
            max_output_tokens: null,
          },
          provider_options: {},
        },
        core: {
          provider_id: '',
          model: '',
          capability_override_enabled: false,
          capabilities: {
            vision: false,
            image_output: false,
            tool_calling: true,
            reasoning: true,
            embedding: false,
          },
          limits: {
            context_window: null,
            max_output_tokens: null,
          },
          provider_options: {},
        },
        embedding: {
          provider_id: '',
          model: '',
          capability_override_enabled: false,
          capabilities: {
            vision: false,
            image_output: false,
            tool_calling: false,
            reasoning: false,
            embedding: true,
          },
          limits: {
            context_window: 8192,
            max_output_tokens: 8192,
          },
          provider_options: {},
        },
        memory_summarizer: {
          provider_id: '',
          model: '',
          capability_override_enabled: false,
          capabilities: {
            vision: false,
            image_output: false,
            tool_calling: true,
            reasoning: true,
            embedding: false,
          },
          limits: {
            context_window: null,
            max_output_tokens: null,
          },
          provider_options: {},
        },
        image_generation: {
          provider_id: '',
          model: '',
          capability_override_enabled: false,
          capabilities: {
            vision: false,
            image_output: true,
            tool_calling: false,
            reasoning: false,
            embedding: false,
          },
          limits: {
            context_window: null,
            max_output_tokens: null,
          },
          provider_options: {},
        },
      },
      model_runtime_overrides: {},
    };

    render(<LLMForm quickMode={false} value={blankValue} onChange={onChange} />);

    expect(await screen.findByText('llm.providerConfiguration.title')).toBeInTheDocument();
    expect(screen.getByText('llm.providerConfiguration.emptyTitle')).toBeInTheDocument();

    const latest = onChange.mock.calls[onChange.mock.calls.length - 1]?.[0] ?? blankValue;

    expect(latest.providers).toEqual({});
    expect(latest.selections.auxiliary.provider_id).toBe('');
    expect(latest.selections.auxiliary.model).toBe('');
    expect(latest.selections.core.provider_id).toBe('');
    expect(latest.selections.core.model).toBe('');
  });

  it('adds a provider instance from a built-in template', async () => {
    const user = userEvent.setup();
    let latestValue: LLMConfig | null = null;

    function ControlledSettingsLlmForm() {
      const [value, setValue] = React.useState({ providers: {}, selections: llmValue.selections, model_runtime_overrides: {} } as unknown as LLMConfig);
      return (
        <LLMForm
          quickMode={false}
          surface="settings"
          view="providers"
          showSectionIntro={false}
          value={value}
          onChange={(nextValue) => {
            latestValue = nextValue;
            setValue(nextValue);
          }}
        />
      );
    }

    render(<ControlledSettingsLlmForm />);

    await user.click(await screen.findByRole('button', { name: 'llm.providerConfiguration.addProvider' }));
    const dialog = screen.getByRole('dialog');
    await user.type(within(dialog).getByLabelText('llm.fields.apiKey'), 'sk-new-openai');
    await user.click(screen.getByRole('button', { name: 'llm.providerConfiguration.saveProvider' }));

    await waitFor(() => {
      expect(Object.values(latestValue?.providers || {}).some(
        (provider) => provider.provider_type === 'openai' && provider.api_key === 'sk-new-openai'
      )).toBe(true);
    });
  });

  it('adds a custom provider with chat models from the provider dialog', async () => {
    const user = userEvent.setup();
    let latestValue: LLMConfig | null = null;

    function ControlledSettingsLlmForm() {
      const [value, setValue] = React.useState({ providers: {}, selections: llmValue.selections, model_runtime_overrides: {} } as unknown as LLMConfig);
      return (
        <LLMForm
          quickMode={false}
          surface="settings"
          view="providers"
          showSectionIntro={false}
          value={value}
          onChange={(nextValue) => {
            latestValue = nextValue;
            setValue(nextValue);
          }}
        />
      );
    }

    render(<ControlledSettingsLlmForm />);

    await user.click(await screen.findByRole('button', { name: 'llm.providerConfiguration.addProvider' }));
    await user.click(screen.getByRole('button', { name: 'llm.providerConfiguration.providerKinds.custom' }));
    const dialog = screen.getByRole('dialog');
    await user.clear(screen.getByLabelText('llm.fields.displayName'));
    await user.type(screen.getByLabelText('llm.fields.displayName'), 'Proxy');
    const providerApiKeyField = within(dialog)
      .getAllByLabelText(/llm.fields.apiKey/)
      .find((field) => field.getAttribute('aria-label') === 'llm.fields.apiKey');
    await user.type(providerApiKeyField!, 'sk-proxy');
    const providerBaseUrlField = within(dialog)
      .getAllByLabelText(/llm.fields.baseUrl/)
      .find((field) => field.getAttribute('aria-label') === 'llm.fields.baseUrl');
    await user.type(providerBaseUrlField!, 'https://proxy.example.com/v1');
    const customModelsField = within(dialog).getByLabelText('llm.providerConfiguration.serviceLabels.chat llm.fields.modelManualEntry');
    await user.type(customModelsField, 'foo-1');
    await user.click(within(dialog).getByRole('button', { name: 'llm.actions.addModel' }));
    await user.type(customModelsField, 'foo-2');
    await user.click(within(dialog).getByRole('button', { name: 'llm.actions.addModel' }));
    await user.click(screen.getByRole('button', { name: 'llm.providerConfiguration.saveProvider' }));

    await waitFor(() => {
      expect(Object.values(latestValue?.providers || {}).some(
        (provider) =>
          provider.provider_type === 'custom' &&
          provider.display_name === 'Proxy' &&
          provider.base_url === 'https://proxy.example.com/v1' &&
          provider.custom_models?.includes('foo-1') &&
          provider.custom_models?.includes('foo-2')
      )).toBe(true);
    });
  });

  it('keeps provider actions outside the scrollable form when the custom editor expands', async () => {
    const user = userEvent.setup();
    render(<LLMFormHarness initialValue={llmValue} quickMode={false} surface="settings" view="providers" />);
    await user.click(await screen.findByRole('button', { name: 'llm.providerConfiguration.addProvider' }));
    const dialog = screen.getByRole('dialog');
    const template = within(dialog).getByRole('button', { name: 'llm.providerConfiguration.providerKinds.custom' });
    await user.click(template);
    const body = template.closest('.overflow-y-auto');
    const save = within(dialog).getByRole('button', { name: 'llm.providerConfiguration.saveProvider' });
    expect(dialog).toHaveClass('flex', 'flex-col');
    expect(body).toHaveClass('min-h-0', 'flex-auto');
    expect(body).not.toContainElement(save);
    expect(save.parentElement).toHaveClass('shrink-0');
  });

  it('disables custom provider save until enabled services have models', async () => {
    const user = userEvent.setup();

    function ControlledSettingsLlmForm() {
      const [value, setValue] = React.useState({ providers: {}, selections: llmValue.selections, model_runtime_overrides: {} } as unknown as LLMConfig);
      return (
        <LLMForm
          quickMode={false}
          surface="settings"
          view="providers"
          showSectionIntro={false}
          value={value}
          onChange={setValue}
        />
      );
    }

    render(<ControlledSettingsLlmForm />);

    await user.click(await screen.findByRole('button', { name: 'llm.providerConfiguration.addProvider' }));
    await user.click(screen.getByRole('button', { name: 'llm.providerConfiguration.providerKinds.custom' }));
    const dialog = screen.getByRole('dialog');
    const saveButton = within(dialog).getByRole('button', { name: 'llm.providerConfiguration.saveProvider' });

    expect(saveButton).toBeDisabled();
    expect(within(dialog).getAllByText('llm.validation.customServiceModelRequired').length).toBeGreaterThan(0);

    const customModelsField = within(dialog).getByLabelText('llm.providerConfiguration.serviceLabels.chat llm.fields.modelManualEntry');
    await user.type(customModelsField, 'foo-1');
    await user.click(within(dialog).getByRole('button', { name: 'llm.actions.addModel' }));

    await waitFor(() => {
      expect(saveButton).toBeEnabled();
    });

    await user.type(customModelsField, 'foo-2');
    expect(saveButton).toBeDisabled();
    expect(within(dialog).getByText('llm.validation.pendingModel')).toBeInTheDocument();
    await user.clear(customModelsField);
    expect(saveButton).toBeEnabled();
    expect(within(dialog).queryByText('llm.validation.pendingModel')).not.toBeInTheDocument();
    await user.type(customModelsField, 'foo-3{Enter}');
    expect(customModelsField).toHaveValue('');
    expect(saveButton).toBeEnabled();
  });

  it('lets custom providers add manual image generation models', async () => {
    const user = userEvent.setup();
    let latestValue: LLMConfig | null = null;

    function ControlledSettingsLlmForm() {
      const [value, setValue] = React.useState({ providers: {}, selections: llmValue.selections, model_runtime_overrides: {} } as unknown as LLMConfig);
      return (
        <LLMForm
          quickMode={false}
          surface="settings"
          view="providers"
          showSectionIntro={false}
          value={value}
          onChange={(nextValue) => {
            latestValue = nextValue;
            setValue(nextValue);
          }}
        />
      );
    }

    render(<ControlledSettingsLlmForm />);

    await user.click(await screen.findByRole('button', { name: 'llm.providerConfiguration.addProvider' }));
    await user.click(screen.getByRole('button', { name: 'llm.providerConfiguration.providerKinds.custom' }));
    const dialog = screen.getByRole('dialog');
    await user.type(within(dialog).getByLabelText('llm.providerConfiguration.serviceLabels.chat llm.fields.modelManualEntry'), 'foo-chat');
    await user.click(within(dialog).getByRole('button', { name: 'llm.actions.addModel' }));

    await user.click(within(dialog).getByRole('switch', { name: 'llm.providerConfiguration.serviceLabels.image_generation' }));
    const saveButton = within(dialog).getByRole('button', { name: 'llm.providerConfiguration.saveProvider' });
    expect(saveButton).toBeDisabled();

    const imageModelField = within(dialog).getByLabelText('llm.providerConfiguration.serviceLabels.image_generation llm.fields.modelManualEntry');
    await user.type(imageModelField, 'foo-image');
    const addModelButtons = within(dialog).getAllByRole('button', { name: 'llm.actions.addModel' });
    await user.click(addModelButtons[addModelButtons.length - 1]);
    await waitFor(() => {
      expect(saveButton).toBeEnabled();
    });
    await user.click(saveButton);

    await waitFor(() => {
      const provider = Object.values(latestValue?.providers || {}).find((item) => item.provider_type === 'custom');
      expect(provider?.model_metadata_overrides?.['foo-image']?.capabilities?.image_output).toBe(true);
    });
  });

  it('uses provider-native image models without a manual image model entry', async () => {
    const user = userEvent.setup();

    render(
      <LLMFormHarness initialValue={llmValue} quickMode={false} surface="settings" view="models" showSectionIntro={false} />
    );

    await user.click(await screen.findByRole('tab', { name: 'llm.scenarios.image_generation.title' }));
    const imagePanel = screen.getByTestId('llm-scenario-image_generation');
    expect(within(imagePanel).getByLabelText('llm.fields.provider')).toHaveTextContent('OpenAI');
    expect(within(imagePanel).getByLabelText('llm.fields.model')).toHaveTextContent('GPT Image 1');
    expect(screen.queryByLabelText('llm.fields.modelManualEntry')).not.toBeInTheDocument();
  });

  it('lets users reveal and hide provider api keys locally', async () => {
    const user = userEvent.setup();

    render(
      <LLMFormHarness initialValue={llmValue} quickMode={false} surface="settings" view="providers" showSectionIntro={false} />
    );

    const providerRow = await screen.findByTestId('llm-provider-row-openai');
    await user.click(within(providerRow).getByRole('button', { name: 'llm.providerConfiguration.editProvider' }));

    const dialog = screen.getByRole('dialog');
    const apiKeyField = await within(dialog).findByLabelText('llm.fields.apiKey');
    const fieldWrapper = apiKeyField.parentElement?.parentElement;

    expect(apiKeyField).toHaveAttribute('type', 'password');

    const toggleButton = within(fieldWrapper as HTMLElement).getByRole('button');
    await user.click(toggleButton);
    expect(apiKeyField).toHaveAttribute('type', 'text');

    await user.click(toggleButton);
    expect(apiKeyField).toHaveAttribute('type', 'password');
  });

  it('shows the registry default base url as the placeholder for a blank built-in provider service', async () => {
    const user = userEvent.setup();
    const glmWithoutBaseUrl = {
      ...llmValue,
      selections: {
        ...llmValue.selections,
        auxiliary: {
          ...llmValue.selections.auxiliary,
          provider_id: 'openai',
          model: 'gpt-5.2',
        },
        core: {
          ...llmValue.selections.core,
          provider_id: 'openai',
          model: 'gpt-5.2',
        },
        embedding: {
          ...llmValue.selections.embedding,
          provider_id: 'glm',
          model: 'embedding-3',
        },
      },
      providers: {
        ...llmValue.providers,
        glm: {
          ...llmValue.providers.glm,
          services: {
            ...llmValue.providers.glm.services,
            chat: {
              ...llmValue.providers.glm.services.chat,
              base_url: '',
            },
          },
        },
      },
    };

    render(
      <LLMFormHarness initialValue={glmWithoutBaseUrl} quickMode />
    );

    const providerList = await screen.findByTestId('llm-provider-list-pane');
    const providerRow = within(providerList).getByTestId('llm-provider-row-glm');
    await user.click(within(providerRow).getByRole('button', { name: 'llm.providerConfiguration.editProvider' }));
    const dialog = screen.getByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: /llm.providerConfiguration.serviceLabels.chat/ }));

    expect(within(dialog).getByLabelText('llm.providerConfiguration.serviceLabels.chat llm.fields.baseUrl')).toHaveAttribute(
      'placeholder',
      'llm.providerConfiguration.inheritBaseUrlPlaceholder'
    );
  });

  it('fills and switches provider plan endpoint base urls in settings', async () => {
    const user = userEvent.setup();

    render(
      <LLMFormHarness initialValue={llmValue} quickMode={false} surface="settings" view="providers" showSectionIntro={false} />
    );

    const providerRow = await screen.findByTestId('llm-provider-row-glm');
    await user.click(within(providerRow).getByRole('button', { name: 'llm.providerConfiguration.editProvider' }));

    const dialog = screen.getByRole('dialog');
    await user.click(within(dialog).getByText('llm.providerPlans.default'));
    fireEvent.click(await screen.findByRole('button', { name: 'Z.ai CodePlan' }));
    expect(within(dialog).getByText('llm.providerPlans.backgroundNotice')).toBeInTheDocument();
    expect(within(dialog).getByLabelText('llm.fields.baseUrl')).toHaveValue(
      'https://open.bigmodel.cn/api/coding/paas/v4'
    );

    await user.click(within(dialog).getByText('China'));
    fireEvent.click(await screen.findByRole('button', { name: 'Global' }));
    expect(within(dialog).getByLabelText('llm.fields.baseUrl')).toHaveValue(
      'https://api.z.ai/api/coding/paas/v4'
    );
  });

});


it('preserves a vendor-only model override', async () => {
  const { cloneModelOverride, isModelOverrideEmpty } = await import('../components/config-forms/llm-provider-workbench-models');
  expect(isModelOverrideEmpty(cloneModelOverride({ vendor: 'deepseek' }))).toBe(false);
  expect(isModelOverrideEmpty(cloneModelOverride({ vendor: 'generic' }))).toBe(false);
  expect(isModelOverrideEmpty(cloneModelOverride({ vendor: null }))).toBe(true);
});
