import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity,
  ArrowLeft,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Download,
  Eye,
  EyeOff,
  Info,
  Loader2,
} from 'lucide-react';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import { useTranslation } from 'react-i18next';

import type { ApiFormat, LLMConfig, TestLLMProviderConnectionResponse } from '@/api/modules/config';
import { localEmbeddingApi, RECOMMENDED_LOCAL_EMBEDDING_MODEL_ID } from '@/api/modules/local-embedding';
import { SelectField } from '@/components/config-forms/fields';
import { LLMProviderTestStatus } from '@/components/config-forms/LLMProviderTestStatus';
import { ProviderIcon } from '@/components/config-forms/provider-icons';
import { cn } from '@/lib/utils';
import { getMemoryModelStatus } from './memoryModelStatus';
import { ONBOARDING_FIELD_CLASS, ONBOARDING_SELECTED_SURFACE_CLASS } from './onboardingStyles';

import { isMaskedApiKey, updateCommonBaseUrl, providerRequiresApiKey } from './onboardingProviderConfig';
import { getPlanEndpointValue } from '@/components/config-forms/llm-provider-plans';
import { useOnboardingProviderSelection } from './useOnboardingProviderSelection';

export interface LLMSetupStepProps {
  disabled?: boolean;
  value: LLMConfig;
  onChange: (next: LLMConfig) => void;
  onValid?: (valid: boolean) => void;
  connectionTestState: LLMConnectionTestState;
  onTestConnection: (force?: boolean) => Promise<boolean>;
  onConnectionConfigPendingChange?: (pending: boolean) => void;
}

export interface LLMConnectionTestState {
  loading: boolean;
  error: string | null;
  result: TestLLMProviderConnectionResponse | null;
}

const fieldClassName =
  cn('h-10 w-full px-3 text-sm', ONBOARDING_FIELD_CLASS);

const secretFieldButtonClassName =
  'absolute inset-y-0 right-2 inline-flex items-center justify-center text-muted-foreground transition hover:text-foreground';

const PROVIDER_TRANSITION_EASE = [0.22, 1, 0.36, 1] as const;

export function LLMSetupStep({
  disabled = false,
  value,
  onChange,
  onValid,
  connectionTestState,
  onTestConnection,
  onConnectionConfigPendingChange,
}: LLMSetupStepProps): JSX.Element {
  const { t } = useTranslation('onboarding');
  const [showApiKey, setShowApiKey] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [localEmbeddingState, setLocalEmbeddingState] = useState<'idle' | 'downloading' | 'ready' | 'failed'>('idle');
  const [localEmbeddingPercent, setLocalEmbeddingPercent] = useState<number | null>(null);
  const localEmbeddingMountedRef = useRef(true);
  const shouldReduceMotion = useReducedMotion();
  const {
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
    providerCards,
    activeProviderCard,
    activeProviderTitle,
    handleSelectCard,
    updateActiveProvider,
    handleActiveProviderPlanChange,
    handleActiveProviderPlanEndpointChange,
  } = useOnboardingProviderSelection({ value, onChange, onValid, onConnectionConfigPendingChange });
  useEffect(() => {
    localEmbeddingMountedRef.current = true;
    return () => {
      localEmbeddingMountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (localEmbeddingState !== 'downloading') {
      return undefined;
    }
    let cancelled = false;
    const poll = async () => {
      try {
        const status = await localEmbeddingApi.getDownloadStatus(RECOMMENDED_LOCAL_EMBEDDING_MODEL_ID);
        if (cancelled || !localEmbeddingMountedRef.current) {
          return;
        }
        const total = status.download?.total_bytes ?? 0;
        const done = status.download?.downloaded_bytes ?? 0;
        if (total > 0) {
          setLocalEmbeddingPercent(Math.min(100, Math.round((done / total) * 100)));
        }
        if (status.status === 'completed') {
          setLocalEmbeddingState('ready');
          setLocalEmbeddingPercent(100);
        } else if (status.status === 'failed' || status.status === 'cancelled') {
          setLocalEmbeddingState('failed');
        }
      } catch {
        // Keep polling transiently until download finishes or user retries.
      }
    };
    const interval = window.setInterval(() => {
      void poll();
    }, 1500);
    return () => {
      cancelled = true;
      window.clearInterval(interval);
    };
  }, [localEmbeddingState]);

  const handleEnableLocalEmbedding = useCallback(async () => {
    setLocalEmbeddingState('downloading');
    setLocalEmbeddingPercent(null);
    try {
      const status = await localEmbeddingApi.downloadModel(
        RECOMMENDED_LOCAL_EMBEDDING_MODEL_ID,
        undefined,
        { autoEnable: true },
      );
      if (!localEmbeddingMountedRef.current) {
        return;
      }
      if (status.status === 'completed') {
        setLocalEmbeddingState('ready');
        setLocalEmbeddingPercent(100);
      } else if (status.status === 'failed' || status.status === 'cancelled') {
        setLocalEmbeddingState('failed');
      }
    } catch {
      if (localEmbeddingMountedRef.current) {
        setLocalEmbeddingState('failed');
      }
    }
  }, []);

  const memoryModelStatus = getMemoryModelStatus(value);
  const memoryModelMissingTitleKey = activeProvider?.provider_plan
    ? 'llmSetup.memoryModelPlanMissingTitle'
    : 'llmSetup.memoryModelMissingTitle';
  const memoryModelMissingBodyKey = activeProvider?.provider_plan
    ? 'llmSetup.memoryModelPlanMissingBody'
    : 'llmSetup.memoryModelMissingBody';

  const renderSecretInput = () => (
    <div className="relative">
      <input
        data-testid="llm-setup-api-key"
        aria-label={t('llmSetup.apiKeyLabel')}
        className={cn(fieldClassName, 'pr-10')}
        type={showApiKey ? 'text' : 'password'}
        autoComplete="off"
        value={activeProvider?.api_key || activeProvider?.services?.chat?.api_key || ''}
        placeholder={t('llmSetup.apiKeyPlaceholder')}
        onFocus={(event) => {
          if (isMaskedApiKey(event.currentTarget.value)) {
            event.currentTarget.select();
          }
        }}
        onChange={(event) => {
          const apiKey = event.target.value;
          updateActiveProvider((provider) => {
            provider.api_key = apiKey;
            for (const service of [provider.services.chat, provider.services.embedding, provider.services.image_generation, provider.services.tts]) {
              service.api_key = apiKey;
            }
          });
        }}
      />
      <button
        type="button"
        className={secretFieldButtonClassName}
        aria-label={showApiKey ? t('llm.providerConfiguration.hideKey') : t('llm.providerConfiguration.showKey')}
        onClick={() => setShowApiKey((current) => !current)}
      >
        {showApiKey ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
      </button>
    </div>
  );

  if (loading) {
    return (
      <div
        data-testid="llm-setup-loading"
        className="flex min-h-[240px] items-center justify-center rounded-2xl border border-dashed border-border bg-muted/20"
      >
        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
        <span className="text-sm text-muted-foreground">{t('llm.loading')}</span>
      </div>
    );
  }

  if (!registry || loadFailed) {
    return (
      <div className="rounded-2xl border border-destructive/30 bg-destructive/5 p-4 text-sm text-destructive">
        <p className="font-medium">{t('llm.loadFailed')}</p>
        <p className="mt-1 text-destructive/80">{t('llm.loadFailedDesc')}</p>
      </div>
    );
  }

  return (
    <fieldset
      disabled={catalogResolutionPending || disabled}
      aria-busy={catalogResolutionPending || disabled}
      className={cn(
        'm-0 min-w-0 border-0 p-0',
        catalogResolutionPending && 'pointer-events-none opacity-60',
      )}
      data-testid="llm-setup-simple"
    >
      <AnimatePresence initial={false} mode="popLayout">
        {providerChooserOpen || !activeProvider ? (
          <motion.section
            key="provider-chooser"
            id="llm-provider-chooser"
            data-testid="llm-provider-chooser"
            layout
            initial={shouldReduceMotion ? false : { opacity: 0, y: -6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={shouldReduceMotion ? undefined : { opacity: 0, y: -4 }}
            transition={
              shouldReduceMotion
                ? { duration: 0 }
                : { duration: 0.22, ease: PROVIDER_TRANSITION_EASE }
            }
            className="space-y-5"
          >
            <div className="flex items-start justify-between gap-4">
              <div className="space-y-2">
                <h3 className="text-base font-semibold text-foreground">{t('llmSetup.providerTitle')}</h3>
                <p className="text-sm leading-6 text-muted-foreground">{t('llmSetup.providerDesc')}</p>
              </div>
              {activeProvider ? (
                <button
                  type="button"
                  data-testid="llm-setup-provider-back"
                  className="inline-flex h-10 shrink-0 items-center gap-2 rounded-lg px-3 text-sm font-medium text-muted-foreground transition-colors duration-200 hover:bg-muted/65 hover:text-foreground focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary/20"
                  onClick={() => setProviderChooserOpen(false)}
                >
                  <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                  {t('llmSetup.backToProviderConfig')}
                </button>
              ) : null}
            </div>

            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {providerCards.map((card) => {
                const selected = selectedCardId === card.id || selectedCardId === card.providerType;
                return (
                  <motion.button
                    key={card.id}
                    type="button"
                    data-testid={`llm-setup-provider-${card.id}`}
                    aria-pressed={selected}
                    onClick={() => handleSelectCard(card)}
                    whileHover={shouldReduceMotion ? undefined : { y: -1 }}
                    whileTap={shouldReduceMotion ? undefined : { scale: 0.985 }}
                    transition={{ duration: shouldReduceMotion ? 0 : 0.14 }}
                    className={cn(
                      'flex min-h-[64px] items-center gap-3 rounded-lg bg-transparent px-4 py-3 text-left shadow-[inset_0_0_0_1px_hsl(var(--border)/0.58)] transition-[background-color,box-shadow,color] duration-200 hover:bg-card hover:shadow-[inset_0_0_0_1px_hsl(var(--border)/0.9),0_8px_24px_-22px_hsl(var(--foreground)/0.28)] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary/20 motion-reduce:transition-none',
                      selected && ONBOARDING_SELECTED_SURFACE_CLASS,
                    )}
                  >
                    <ProviderIcon
                      providerId={String(card.providerType)}
                      iconName={card.iconName}
                      displayName={card.title}
                    />
                    <span className="min-w-0">
                      <span className="block text-sm font-semibold text-foreground">{card.title}</span>
                    </span>
                  </motion.button>
                );
              })}
            </div>
          </motion.section>
        ) : activeProvider ? (
          <motion.section
            key={`provider-config-${selectedCardId}`}
            id="llm-provider-config"
            data-testid="llm-provider-config"
            initial={shouldReduceMotion ? false : { opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            exit={shouldReduceMotion ? undefined : { opacity: 0, y: 6 }}
            transition={
              shouldReduceMotion
                ? { duration: 0 }
                : { duration: 0.26, ease: PROVIDER_TRANSITION_EASE }
            }
            className="w-full min-w-0 space-y-4"
          >
            <div
              data-testid="llm-setup-provider-summary"
              aria-live="polite"
              className="flex min-h-[48px] items-center justify-between gap-4 py-1"
            >
              <div className="flex min-w-0 items-center gap-3">
                <ProviderIcon
                  providerId={String(activeProvider.provider_type)}
                  iconName={activeProviderCard?.iconName}
                  displayName={activeProviderTitle}
                  className="h-8 w-8 rounded-sm bg-transparent shadow-none"
                />
                <span className="min-w-0">
                  <span className="block text-xs text-muted-foreground">{t('llmSetup.selectedProvider')}</span>
                  <span className="block truncate text-sm font-semibold text-foreground">{activeProviderTitle}</span>
                </span>
              </div>
              <button
                type="button"
                data-testid="llm-setup-provider-change"
                aria-expanded="false"
                aria-controls="llm-provider-chooser"
                className="inline-flex h-9 shrink-0 items-center gap-1 px-0 text-sm font-medium text-muted-foreground transition-colors duration-200 hover:text-foreground focus-visible:outline-hidden focus-visible:text-foreground focus-visible:underline motion-reduce:transition-none"
                onClick={() => setProviderChooserOpen(true)}
              >
                {t('llmSetup.changeProvider')}
                <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>

            <div className="space-y-6 pb-1 pt-1">
              <p className="max-w-3xl text-xs leading-5 text-muted-foreground">
                {activeProvider.provider_type === 'custom'
                  ? t('llmSetup.customRelaySelectedHint')
                  : t('llmSetup.builtinSelectedHint')}
              </p>

              {activeProvider.provider_type !== 'custom' && activeProviderPlans.length > 0 ? (
                <label className="flex flex-col gap-2">
                  <span className="text-sm font-medium">{t('llm.fields.providerPlan')}</span>
                  <SelectField
                    value={activeProvider.provider_plan || ''}
                    allowEmpty
                    placeholder={t('llm.providerPlans.default')}
                    options={activeProviderPlans.map((plan) => ({
                      label: plan.display_name || plan.id,
                      value: plan.id,
                    }))}
                    onChange={handleActiveProviderPlanChange}
                  />
                </label>
              ) : null}

              {activeProvider.provider_type !== 'custom' && activeProviderPlanEndpoints.length > 0 ? (
                <label className="flex flex-col gap-2">
                  <span className="text-sm font-medium">{t('llm.fields.providerEndpoint')}</span>
                  <SelectField
                    value={getPlanEndpointValue(activeProviderPlan, activeProvider.base_url || activeProvider.services.chat.base_url)}
                    allowEmpty={false}
                    placeholder={t('llm.providerPlans.customEndpoint')}
                    options={activeProviderPlanEndpoints.map((endpoint) => ({
                      label: endpoint.label || endpoint.country || endpoint.id,
                      value: endpoint.id,
                    }))}
                    onChange={handleActiveProviderPlanEndpointChange}
                  />
                </label>
              ) : null}

              {catalogResolutionError ? (
                <div
                  role="alert"
                  className="rounded-lg bg-destructive/5 px-3.5 py-3 text-sm text-destructive"
                >
                  {t('llmSetup.planLoadFailed')}
                </div>
              ) : null}

              {memoryModelStatus === 'missing' ? (
                <div
                  data-testid="llm-setup-embedding-row"
                  role="status"
                  className="flex flex-col gap-2.5 rounded-lg bg-secondary/55 px-3 py-2.5 text-secondary-foreground"
                >
                  <div className="flex items-start gap-2.5">
                    {localEmbeddingState === 'ready' ? (
                      <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400" aria-hidden="true" />
                    ) : (
                      <Info className="mt-0.5 h-4 w-4 shrink-0 opacity-80" aria-hidden="true" />
                    )}
                    <span className="flex min-w-0 flex-col gap-0.5 sm:flex-row sm:items-baseline sm:gap-2">
                      <span className="shrink-0 text-sm font-medium">{t(memoryModelMissingTitleKey)}</span>
                      <span className="text-xs leading-5 text-secondary-foreground/70">
                        {t(memoryModelMissingBodyKey)}
                      </span>
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-2 pl-6">
                    {localEmbeddingState === 'ready' ? (
                      <span
                        data-testid="llm-setup-local-embedding-ready"
                        className="text-xs font-medium text-emerald-700 dark:text-emerald-300"
                      >
                        {t('llmSetup.localEmbedding.ready')}
                      </span>
                    ) : localEmbeddingState === 'downloading' ? (
                      <span
                        data-testid="llm-setup-local-embedding-downloading"
                        className="inline-flex items-center gap-1.5 text-xs text-secondary-foreground/80"
                      >
                        <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                        {localEmbeddingPercent !== null
                          ? t('llmSetup.localEmbedding.downloadingPercent', { percent: localEmbeddingPercent })
                          : t('llmSetup.localEmbedding.downloading')}
                      </span>
                    ) : (
                      <>
                        <button
                          type="button"
                          data-testid="llm-setup-enable-local-embedding"
                          disabled={disabled}
                          onClick={() => void handleEnableLocalEmbedding()}
                          className="inline-flex h-7 items-center gap-1.5 rounded-md bg-background/80 px-2.5 text-xs font-medium text-foreground shadow-xs ring-1 ring-border/60 transition hover:bg-background disabled:opacity-60"
                        >
                          <Download className="h-3.5 w-3.5" aria-hidden="true" />
                          {localEmbeddingState === 'failed'
                            ? t('llmSetup.localEmbedding.retry')
                            : t('llmSetup.localEmbedding.enableCta')}
                        </button>
                        {localEmbeddingState === 'failed' ? (
                          <span
                            data-testid="llm-setup-local-embedding-failed"
                            className="text-xs text-destructive"
                          >
                            {t('llmSetup.localEmbedding.failed')}
                          </span>
                        ) : null}
                      </>
                    )}
                  </div>
                </div>
              ) : null}

              {activeProvider.provider_type === 'custom' ? (
                <div className="grid gap-4 md:grid-cols-2">
                  <label className="flex flex-col gap-2">
                    <span className="text-sm font-medium">{t('llmSetup.baseUrlLabel')}</span>
                    <input
                      data-testid="llm-setup-base-url"
                      aria-label={t('llmSetup.baseUrlLabel')}
                      className={fieldClassName}
                      value={activeProvider.base_url || activeProvider.services.chat.base_url || ''}
                      placeholder={t('llmSetup.baseUrlPlaceholder')}
                      onChange={(event) => {
                        const baseUrl = event.target.value;
                        updateActiveProvider((provider) => {
                          updateCommonBaseUrl(provider, baseUrl);
                        });
                      }}
                    />
                  </label>

                  <label className="flex flex-col gap-2">
                    <span className="text-sm font-medium">{t('llmSetup.coreModelLabel')}</span>
                    <input
                      data-testid="llm-setup-custom-model"
                      aria-label={t('llmSetup.coreModelLabel')}
                      className={fieldClassName}
                      value={currentCoreModel}
                      placeholder={t('llmSetup.coreModelPlaceholder')}
                      onChange={(event) => {
                        const model = event.target.value;
                        updateActiveProvider(
                          (provider) => {
                            provider.custom_default_model = model;
                          },
                          { core: model, auxiliary: currentContextModel || model }
                        );
                      }}
                    />
                  </label>
                </div>
              ) : null}

              <div className="space-y-2">
                <span className="text-sm font-medium">
                  {!providerRequiresApiKey(activeProvider)
                    ? t('llmSetup.apiKeyOptionalLabel')
                    : t('llmSetup.apiKeyLabel')}
                </span>
                <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                  <div className="min-w-0 flex-1">{renderSecretInput()}</div>
                  <button
                    type="button"
                    className="inline-flex h-10 shrink-0 items-center justify-center gap-2 rounded-lg bg-muted/45 px-3.5 text-sm font-medium text-muted-foreground transition-[background-color,color,transform] duration-200 hover:bg-muted/70 hover:text-foreground active:translate-y-px focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary/25 disabled:cursor-not-allowed disabled:opacity-60"
                    disabled={connectionTestState.loading}
                    onClick={() => void onTestConnection(true)}
                  >
                    {connectionTestState.loading ? (
                      <Loader2 className="h-4 w-4 animate-spin" />
                    ) : (
                      <Activity className="h-4 w-4" />
                    )}
                    <span>
                      {connectionTestState.loading
                        ? t('llmSetup.verifyingConnection')
                        : t('llmSetup.verifyConnection')}
                    </span>
                  </button>
                </div>
              </div>

              {connectionTestState.error || connectionTestState.result ? (
                <LLMProviderTestStatus
                  error={connectionTestState.error}
                  result={connectionTestState.result}
                />
              ) : null}

              <div className="pt-1">
                <button
                  type="button"
                  data-testid="llm-setup-advanced-toggle"
                  aria-expanded={showAdvanced}
                  aria-controls="llm-setup-advanced-settings"
                  className="-ml-2 inline-flex h-9 items-center gap-1.5 rounded-lg px-2 text-sm font-medium text-muted-foreground transition-colors duration-200 hover:bg-muted/45 hover:text-foreground focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary/20"
                  onClick={() => setShowAdvanced((current) => !current)}
                >
                  <ChevronDown
                    className={cn('h-4 w-4 transition-transform duration-200', showAdvanced && 'rotate-180')}
                    aria-hidden="true"
                  />
                  {showAdvanced ? t('llmSetup.hideAdvanced') : t('llmSetup.showAdvanced')}
                </button>
              </div>

              <AnimatePresence initial={false}>
                {showAdvanced ? (
                  <motion.div
                    id="llm-setup-advanced-settings"
                    key="advanced-settings"
                    initial={shouldReduceMotion ? false : { opacity: 0, y: -4 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={shouldReduceMotion ? undefined : { opacity: 0, y: -4 }}
                    transition={{ duration: shouldReduceMotion ? 0 : 0.2, ease: PROVIDER_TRANSITION_EASE }}
                    className="grid gap-4 rounded-lg bg-muted/25 p-4 md:grid-cols-2"
                  >
                    {activeProvider.provider_type === 'custom' ? (
                      <label className="flex flex-col gap-2">
                        <span className="text-sm font-medium">{t('llmSetup.customNameLabel')}</span>
                        <input
                          data-testid="llm-setup-custom-name"
                          aria-label={t('llmSetup.customNameLabel')}
                          className={fieldClassName}
                          value={activeProvider.display_name || ''}
                          onChange={(event) => {
                            const displayName = event.target.value;
                            updateActiveProvider((provider) => {
                              provider.display_name = displayName;
                            });
                          }}
                        />
                      </label>
                    ) : null}

                    {activeProvider.provider_type !== 'custom' ? (
                      <label className="flex flex-col gap-2 md:col-span-2">
                        <span className="text-sm font-medium">{t('llmSetup.baseUrlOptionalLabel')}</span>
                        <input
                          data-testid="llm-setup-base-url"
                          aria-label={t('llmSetup.baseUrlOptionalLabel')}
                          className={fieldClassName}
                          value={activeProvider.base_url || ''}
                          placeholder={activeProviderMeta?.default_base_url || t('llmSetup.baseUrlDefaultPlaceholder')}
                          onChange={(event) => {
                            const baseUrl = event.target.value;
                            updateActiveProvider((provider) => {
                              updateCommonBaseUrl(provider, baseUrl);
                            });
                          }}
                        />
                      </label>
                    ) : (
                      <label className="flex flex-col gap-2">
                        <span className="text-sm font-medium">{t('llmSetup.apiFormatLabel')}</span>
                        <select
                          data-testid="llm-setup-api-format"
                          aria-label={t('llmSetup.apiFormatLabel')}
                          className={fieldClassName}
                          value={activeProvider.api_format || 'openai'}
                          onChange={(event) => {
                            const apiFormat = event.target.value as ApiFormat;
                            updateActiveProvider((provider) => {
                              provider.api_format = apiFormat;
                            });
                          }}
                        >
                          <option value="openai">{t('llm.apiFormatOptions.openai')}</option>
                          <option value="anthropic">{t('llm.apiFormatOptions.anthropic')}</option>
                        </select>
                      </label>
                    )}

                    {activeProvider.provider_type !== 'custom' ? (
                      <label className="flex flex-col gap-2" data-testid="llm-setup-core-model">
                        <span className="text-sm font-medium">{t('llmSetup.coreModelLabel')}</span>
                        <SelectField
                          className="w-full"
                          triggerClassName={fieldClassName}
                          value={currentCoreModel}
                          ariaLabel={t('llmSetup.coreModelLabel')}
                          allowEmpty={false}
                          placeholder={t('llmSetup.coreModelPlaceholder')}
                          searchable
                          searchThreshold={10}
                          searchPlaceholder={t('llm.modelSelection.searchPlaceholder')}
                          noResultsText={t('llm.modelSelection.noSearchResults')}
                          options={activeChatModelOptions}
                          onChange={(model) => {
                            updateActiveProvider(
                              () => undefined,
                              { core: model, auxiliary: currentContextModel || model }
                            );
                          }}
                        />
                      </label>
                    ) : null}

                    <label
                      className={cn('flex flex-col gap-2', activeProvider.provider_type === 'custom' && 'md:col-span-2')}
                      data-testid="llm-setup-fast-model"
                    >
                      <span className="text-sm font-medium">{t('llmSetup.fastModelLabel')}</span>
                      {activeProvider.provider_type === 'custom' ? (
                        <input
                          aria-label={t('llmSetup.fastModelLabel')}
                          className={fieldClassName}
                          value={currentContextModel}
                          placeholder={currentCoreModel || t('llmSetup.fastModelPlaceholder')}
                          onChange={(event) => {
                            const model = event.target.value;
                            updateActiveProvider(
                              () => undefined,
                              { core: currentCoreModel, auxiliary: model || currentCoreModel }
                            );
                          }}
                        />
                      ) : (
                        <SelectField
                          className="w-full"
                          triggerClassName={fieldClassName}
                          value={currentContextModel}
                          ariaLabel={t('llmSetup.fastModelLabel')}
                          allowEmpty={false}
                          placeholder={currentCoreModel || t('llmSetup.fastModelPlaceholder')}
                          searchable
                          searchThreshold={10}
                          searchPlaceholder={t('llm.modelSelection.searchPlaceholder')}
                          noResultsText={t('llm.modelSelection.noSearchResults')}
                          options={activeChatModelOptions}
                          onChange={(model) => {
                            updateActiveProvider(
                              () => undefined,
                              { core: currentCoreModel, auxiliary: model }
                            );
                          }}
                        />
                      )}
                    </label>
                  </motion.div>
                ) : null}
              </AnimatePresence>
            </div>
          </motion.section>
        ) : null}
      </AnimatePresence>
    </fieldset>
  );
}

export default LLMSetupStep;
