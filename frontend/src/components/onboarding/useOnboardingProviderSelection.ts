import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  configApi,
  type LLMConfig,
  type LLMCustomProviderTemplateData,
  type LLMProvider,
  type LLMProviderConfig,
  type LLMProviderMeta,
  type LLMProviderRegistry,
  resolveProviderModels,
} from '@/api/modules/config';
import { buildRegistryFromCatalog, cloneProvider } from '@/components/config-forms/llm-form-state';

import {
  getActiveProviderId,
  updateCommonBaseUrl,
  isValidConfig,
  getProviderType,
  buildNextConfig,
  findExistingProviderByType,
  createProviderFromMeta,
  createCustomProvider,
} from './onboardingProviderConfig';
import { getPlanDefaultBaseUrl } from '@/components/config-forms/llm-provider-plans';

type QuickProviderCard = {
  id: string;
  providerType: LLMProvider | 'custom';
  title: string;
  iconName?: string;
  meta?: LLMProviderMeta;
};

const QUICK_PROVIDER_PRIORITY = [
  'openai',
  'anthropic',
  'gemini',
  'deepseek',
  'dashscope',
  'glm',
  'kimi',
  'grok',
  'minimax',
];

interface ProviderSelectionOptions {
  value: LLMConfig;
  onChange: (value: LLMConfig) => void;
  onValid?: (valid: boolean) => void;
  onConnectionConfigPendingChange?: (pending: boolean) => void;
}

export function useOnboardingProviderSelection({ value, onChange, onValid, onConnectionConfigPendingChange }: ProviderSelectionOptions) {
  const { t } = useTranslation('onboarding');
  const [registry, setRegistry] = useState<LLMProviderRegistry | null>(null);
  const [customTemplate, setCustomTemplate] = useState<LLMCustomProviderTemplateData | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [catalogResolutionPending, setCatalogResolutionPending] = useState(false);
  const [catalogResolutionError, setCatalogResolutionError] = useState(false);
  const catalogResolutionRequestIdRef = useRef(0);
  const initialProvidersRef = useRef(value.providers);
  const activeProviderId = getActiveProviderId(value);
  const activeProvider = activeProviderId ? value.providers?.[activeProviderId] : undefined;
  // A recovered provider may already contain an endpoint, models or credentials.
  const [hasProviderDraft, setHasProviderDraft] = useState(Boolean(activeProvider));
  const [providerChooserOpen, setProviderChooserOpen] = useState(() => !activeProviderId);
  const activeProviderMeta = activeProvider?.provider_type === 'custom'
    ? undefined
    : registry?.providers.find((provider) => provider.id === activeProvider?.provider_type);
  const activeProviderPlans = activeProviderMeta?.plans || [];
  const activeProviderPlan = activeProviderPlans.find((plan) => plan.id === activeProvider?.provider_plan);
  const activeProviderPlanEndpoints = activeProviderPlan?.endpoints || [];
  const selectedCardId = activeProvider?.provider_type === 'custom'
    ? 'custom'
    : activeProvider?.provider_type || '';
  const currentCoreModel = value.selections?.core?.model || '';
  const currentContextModel = value.selections?.auxiliary?.model || '';
  const activeChatModelOptions = useMemo(() => {
    if (!registry || !activeProviderId || !activeProvider || activeProvider.provider_type === 'custom') {
      return [];
    }

    return resolveProviderModels(registry, activeProviderId, activeProvider).chat_models
      .filter((model) => !model.hidden)
      .map((model) => ({ label: model.id, value: model.id }));
  }, [activeProvider, activeProviderId, registry]);
  useEffect(() => () => {
    catalogResolutionRequestIdRef.current += 1;
    onConnectionConfigPendingChange?.(false);
  }, [onConnectionConfigPendingChange]);

  const canSubmit = !loading && !loadFailed && !providerChooserOpen && !catalogResolutionPending && isValidConfig(value);
  useEffect(() => {
    onValid?.(canSubmit);
  }, [canSubmit, onValid]);

  useEffect(() => {
    let cancelled = false;

    const loadRegistry = async () => {
      try {
        setLoading(true);
        setLoadFailed(false);
        const [catalog, template] = await Promise.all([
          configApi.resolveLLMProviderCatalog({ providers: initialProvidersRef.current }),
          configApi.getLLMCustomProviderTemplate(),
        ]);
        if (cancelled) {
          return;
        }
        setCustomTemplate(template);
        setRegistry(buildRegistryFromCatalog(catalog, template));
      } catch {
        if (!cancelled) {
          setLoadFailed(true);
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    };

    void loadRegistry();
    return () => {
      cancelled = true;
    };
  }, []);

  const providerCards = useMemo<QuickProviderCard[]>(() => {
    if (!registry) {
      return [];
    }

    const builtInCards = registry.providers
      .filter((provider) => provider.source !== 'custom')
      .filter((provider) => provider.id === (provider.provider_type || provider.id))
      .sort((left, right) => {
        const leftIndex = QUICK_PROVIDER_PRIORITY.indexOf(left.id);
        const rightIndex = QUICK_PROVIDER_PRIORITY.indexOf(right.id);
        const normalizedLeft = leftIndex === -1 ? QUICK_PROVIDER_PRIORITY.length : leftIndex;
        const normalizedRight = rightIndex === -1 ? QUICK_PROVIDER_PRIORITY.length : rightIndex;
        if (normalizedLeft !== normalizedRight) {
          return normalizedLeft - normalizedRight;
        }
        return (left.display_name || left.id).localeCompare(right.display_name || right.id);
      })
      .map((provider) => ({
        id: provider.id,
        providerType: getProviderType(provider),
        title: t(`llm.providers.${provider.id}.name`, { defaultValue: provider.display_name || provider.id }),
        iconName: provider.icon,
        meta: provider,
      }));

    return [
      ...builtInCards,
      {
        id: 'custom',
        providerType: 'custom',
        title: t('llmSetup.customRelayTitle'),
        iconName: 'custom',
      },
    ];
  }, [registry, t]);

  const activeProviderCard = providerCards.find(
    (card) => selectedCardId === card.id || selectedCardId === card.providerType,
  );
  const activeProviderTitle = activeProvider?.provider_type === 'custom'
    ? activeProvider.display_name || activeProviderCard?.title || t('llmSetup.selectedProvider')
    : activeProviderCard?.title || activeProvider?.display_name || t('llmSetup.selectedProvider');

  const commitProvider = (
    providerId: string,
    provider: LLMProviderConfig,
    overrides?: Partial<Record<'core' | 'auxiliary' | 'embedding', string>>
  ) => {
    if (!registry) {
      return;
    }
    catalogResolutionRequestIdRef.current += 1;
    setCatalogResolutionPending(false);
    onConnectionConfigPendingChange?.(false);
    setCatalogResolutionError(false);
    onChange(buildNextConfig(value, registry, providerId, provider, overrides));
  };

  const commitProviderWithResolvedRegistry = async (
    providerId: string,
    provider: LLMProviderConfig,
    overrides?: Partial<Record<'core' | 'auxiliary' | 'embedding', string>>
  ) => {
    if (!registry) {
      return;
    }

    const requestId = ++catalogResolutionRequestIdRef.current;
    setCatalogResolutionError(false);
    if (!customTemplate) {
      onChange(buildNextConfig(value, registry, providerId, provider, overrides));
      return;
    }

    setCatalogResolutionPending(true);
    onConnectionConfigPendingChange?.(true);
    try {
      const catalog = await configApi.resolveLLMProviderCatalog({ providers: { [providerId]: provider } });
      if (requestId !== catalogResolutionRequestIdRef.current) {
        return;
      }
      const nextRegistry = buildRegistryFromCatalog(catalog, customTemplate);
      setRegistry(nextRegistry);
      onChange(buildNextConfig(value, nextRegistry, providerId, provider, overrides));
    } catch {
      if (requestId === catalogResolutionRequestIdRef.current) {
        setCatalogResolutionError(true);
      }
    } finally {
      if (requestId === catalogResolutionRequestIdRef.current) {
        setCatalogResolutionPending(false);
        onConnectionConfigPendingChange?.(false);
      }
    }
  };

  const handleSelectCard = (card: QuickProviderCard) => {
    if (!registry) {
      return;
    }

    setHasProviderDraft(false);
    if (card.providerType === 'custom') {
      const existing = findExistingProviderByType(value, 'custom');
      const providerId = existing?.[0] || 'custom';
      const provider = createCustomProvider(
        t('llmSetup.customRelayTitle'),
        customTemplate?.defaults,
        existing?.[1]
      );
      commitProvider(providerId, provider);
      setProviderChooserOpen(false);
      return;
    }

    if (!card.meta) {
      return;
    }
    const existing = findExistingProviderByType(value, card.providerType);
    const providerId = existing?.[0] || card.meta.id;
    const provider = createProviderFromMeta(card.meta, existing?.[1]);
    commitProvider(providerId, provider);
    setProviderChooserOpen(false);
  };

  const updateActiveProvider = (
    updater: (draft: LLMProviderConfig) => void,
    overrides?: Partial<Record<'core' | 'auxiliary' | 'embedding', string>>
  ) => {
    if (!activeProviderId || !activeProvider) {
      return;
    }
    const nextProvider = cloneProvider(activeProvider);
    updater(nextProvider);
    setHasProviderDraft(true);
    commitProvider(activeProviderId, nextProvider, overrides);
  };

  const handleActiveProviderPlanChange = (planId: string) => {
    if (!activeProviderId || !activeProvider) {
      return;
    }
    const selectedPlan = activeProviderPlans.find((plan) => plan.id === planId);
    const defaultBaseUrl = getPlanDefaultBaseUrl(selectedPlan, activeProviderMeta?.default_base_url || '');
    const nextProvider = cloneProvider(activeProvider);
    nextProvider.provider_plan = planId || null;
    updateCommonBaseUrl(nextProvider, defaultBaseUrl);
    if (!planId) {
      nextProvider.services.embedding.enabled = Boolean(activeProviderMeta?.resolved_embedding_models?.length);
      nextProvider.services.image_generation.enabled = false;
    } else {
      if (selectedPlan?.embedding_models !== undefined && selectedPlan.embedding_models !== null) {
        nextProvider.services.embedding.enabled = selectedPlan.embedding_models.length > 0;
      }
      if (selectedPlan?.image_generation_models !== undefined && selectedPlan.image_generation_models !== null) {
        nextProvider.services.image_generation.enabled = selectedPlan.image_generation_models.length > 0;
      }
    }
    setHasProviderDraft(true);
    void commitProviderWithResolvedRegistry(activeProviderId, nextProvider, {
      core: selectedPlan?.default_model || undefined,
      auxiliary: selectedPlan?.default_classify_model || selectedPlan?.default_model || undefined,
      embedding: nextProvider.services.embedding.enabled ? undefined : '',
    });
  };

  const handleActiveProviderPlanEndpointChange = (endpointId: string) => {
    if (!activeProviderId || !activeProvider || !activeProviderPlan) {
      return;
    }
    const selectedEndpoint = activeProviderPlan.endpoints?.find((endpoint) => endpoint.id === endpointId);
    if (!selectedEndpoint) {
      return;
    }
    updateActiveProvider((provider) => {
      updateCommonBaseUrl(provider, selectedEndpoint.base_url);
    });
  };

  return {
    activeProvider,
    activeProviderMeta,
    activeProviderPlans,
    activeProviderPlan,
    activeProviderPlanEndpoints,
    selectedCardId,
    currentCoreModel,
    currentContextModel,
    activeChatModelOptions,
    loadFailed,
    loading,
    registry,
    catalogResolutionPending,
    catalogResolutionError,
    providerChooserOpen,
    setProviderChooserOpen,
    hasProviderDraft,
    providerCards,
    activeProviderCard,
    activeProviderTitle,
    handleSelectCard,
    updateActiveProvider,
    handleActiveProviderPlanChange,
    handleActiveProviderPlanEndpointChange,
  };
}
