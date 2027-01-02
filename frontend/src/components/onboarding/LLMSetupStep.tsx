import {
  Activity,
  ArrowLeft,
  CheckCircle2,
  ChevronRight,
  Download,
  Info,
  Loader2,
} from 'lucide-react';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import { useRef } from 'react';
import { useTranslation } from 'react-i18next';

import type { LLMConfig, TestLLMProviderConnectionResponse } from '@/api/modules/config';
import type { useLocalEmbeddingActivation } from '@/hooks/useLocalEmbeddingActivation';
import { SelectField } from '@/components/config-forms/fields';
import { LLMProviderTestStatus } from '@/components/config-forms/LLMProviderTestStatus';
import { ProviderIcon } from '@/components/config-forms/provider-icons';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { useDiscardGuard } from '@/components/ui/discard-changes-dialog';
import { FieldRow } from '@/components/ui/field-row';
import { SecretField } from '@/components/ui/secret-field';
import { cn } from '@/lib/utils';
import type { MemoryModelStatus } from './memoryModelStatus';
import { ONBOARDING_FIELD_CLASS } from './onboardingStyles';
import { SELECTED_SURFACE_CLASS } from '@/components/ui/formStyles';

import { OnboardingModelFields } from './OnboardingModelFields';
import { ChatModelNotice } from '@/components/config-forms/ChatModelNotice';
import { isMaskedApiKey, providerRequiresApiKey } from './onboardingProviderConfig';
import { getPlanEndpointValue } from '@/components/config-forms/llm-provider-plans';
import { useOnboardingProviderSelection } from './useOnboardingProviderSelection';

export interface LLMSetupStepProps {
  disabled?: boolean;
  value: LLMConfig;
  hasProviderDraft: boolean;
  memoryModelStatus: MemoryModelStatus;
  localEmbedding: ReturnType<typeof useLocalEmbeddingActivation>;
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

const PROVIDER_TRANSITION_EASE = [0.22, 1, 0.36, 1] as const;

export function LLMSetupStep({
  disabled = false,
  value,
  hasProviderDraft,
  memoryModelStatus,
  localEmbedding,
  onChange,
  onValid,
  connectionTestState,
  onTestConnection,
  onConnectionConfigPendingChange,
}: LLMSetupStepProps): JSX.Element {
  const { t } = useTranslation('onboarding');
  const { state: localEmbeddingState, percent: localEmbeddingPercent } = localEmbedding;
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
  const apiKeyField = useRef<HTMLInputElement>(null);
  const changeProvider = useDiscardGuard({
    dirty: hasProviderDraft,
    busy: disabled || catalogResolutionPending,
    scope: selectedCardId,
  });
  const selectedOff = memoryModelStatus === 'selectedOff';
  const layerDisabled = memoryModelStatus === 'layerDisabled';
  const showEmbeddingHint = selectedOff || layerDisabled || memoryModelStatus === 'missing';
  const failed = localEmbeddingState === 'failed' || localEmbeddingState === 'unconfirmed';
  const titleKey = selectedOff || layerDisabled
    ? 'llmSetup.semanticSearchOff'
    : activeProvider?.provider_plan ? 'llmSetup.memoryModelPlanMissingTitle' : 'llmSetup.memoryModelMissingTitle';
  const bodyKey = layerDisabled ? 'llmSetup.layerDisabled'
    : selectedOff ? 'llmSetup.selectedEmbeddingOff'
    : activeProvider?.provider_plan ? 'llmSetup.memoryModelPlanMissingBody' : 'llmSetup.memoryModelMissingBody';

  const setApiKey = (apiKey: string) => {
    updateActiveProvider((provider) => {
      provider.api_key = apiKey;
      for (const service of [provider.services.chat, provider.services.embedding, provider.services.image_generation, provider.services.tts]) {
        service.api_key = apiKey;
      }
    });
  };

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
                  className="inline-flex h-10 shrink-0 items-center gap-2 rounded-lg px-3 text-sm font-medium text-muted-foreground transition-colors duration-200 hover:bg-muted/65 hover:text-foreground focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                  onClick={() => setProviderChooserOpen(false)}
                >
                  <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                  {t('llmSetup.backToProviderConfig')}
                </button>
              ) : null}
            </div>

            <div className="grid gap-3 sm:grid-cols-2 md:grid-cols-3">
              {providerCards.map((card) => {
                const selected = selectedCardId === card.id || selectedCardId === card.providerType;
                return (
                  <motion.button
                    key={card.id}
                    type="button"
                    data-testid={`llm-setup-provider-${card.id}`}
                    aria-pressed={selected}
                    onClick={() => {
                      if (selected) setProviderChooserOpen(false);
                      else changeProvider.request(() => handleSelectCard(card));
                    }}
                    whileHover={shouldReduceMotion ? undefined : { y: -1 }}
                    whileTap={shouldReduceMotion ? undefined : { scale: 0.985 }}
                    transition={{ duration: shouldReduceMotion ? 0 : 0.14 }}
                    className={cn(
                      'flex min-h-[64px] items-center gap-3 rounded-lg bg-transparent px-4 py-3 text-left shadow-[inset_0_0_0_1px_hsl(var(--border)/0.58)] transition-[background-color,box-shadow,color] duration-200 hover:bg-card hover:shadow-[inset_0_0_0_1px_hsl(var(--border)/0.9),0_8px_24px_-22px_hsl(var(--shadow-color)/0.28)] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring motion-reduce:transition-none',
                      selected && SELECTED_SURFACE_CLASS,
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
                disabled={connectionTestState.loading}
                aria-expanded="false"
                aria-controls="llm-provider-chooser"
                className="inline-flex h-9 shrink-0 items-center gap-1 px-0 text-sm font-medium text-muted-foreground transition-colors duration-200 hover:text-foreground focus-visible:outline-hidden focus-visible:text-foreground focus-visible:underline motion-reduce:transition-none"
                onClick={() => setProviderChooserOpen(true)}
              >
                {t('llmSetup.changeProvider')}
                <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>

            <div className="space-y-4 pb-1">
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

              <OnboardingModelFields
                provider={activeProvider}
                defaultBaseUrl={activeProviderMeta?.default_base_url}
                currentCoreModel={currentCoreModel}
                currentContextModel={currentContextModel}
                activeChatModelOptions={activeChatModelOptions}
                updateActiveProvider={updateActiveProvider}
              >
                <FieldRow label={t(providerRequiresApiKey(activeProvider) ? 'llmSetup.apiKeyLabel' : 'llmSetup.apiKeyOptionalLabel')}>
                  {(attrs) => (
                    <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                      <div className="min-w-0 flex-1">
                        <SecretField
                          {...attrs}
                          ref={apiKeyField}
                          data-testid="llm-setup-api-key"
                          aria-label={t('llmSetup.apiKeyLabel')}
                          className={ONBOARDING_FIELD_CLASS}
                          showLabel={t('llm.providerConfiguration.showKey')}
                          hideLabel={t('llm.providerConfiguration.hideKey')}
                          value={activeProvider.api_key || activeProvider.services.chat.api_key || ''}
                          placeholder={t('llmSetup.apiKeyPlaceholder')}
                          onFocus={(event) => {
                            if (isMaskedApiKey(event.currentTarget.value)) event.currentTarget.select();
                          }}
                          onChange={(event) => setApiKey(event.target.value)}
                        />
                      </div>
                      <Button
                        type="button"
                        variant="secondary"
                        size="lg"
                        className="shrink-0 rounded-lg bg-muted/45 px-3.5 text-muted-foreground"
                        busy={connectionTestState.loading}
                        onClick={() => void onTestConnection(true)}
                      >
                        {!connectionTestState.loading && <Activity className="h-4 w-4" />}
                        {t(connectionTestState.loading ? 'llmSetup.verifyingConnection' : 'llmSetup.verifyConnection')}
                      </Button>
                    </div>
                  )}
                </FieldRow>

                {connectionTestState.error || connectionTestState.result ? (
                  <LLMProviderTestStatus
                    error={connectionTestState.error}
                    result={connectionTestState.result}
                  />
                ) : null}
              </OnboardingModelFields>
              <ChatModelNotice registry={registry} provider={activeProvider} model={currentCoreModel} />
              {currentContextModel !== currentCoreModel && value.selections.auxiliary.provider_id === value.selections.core.provider_id && (
                <ChatModelNotice registry={registry} provider={activeProvider} model={currentContextModel} />
              )}

              {localEmbeddingState === 'ready' ? (
                <div role="status" data-testid="llm-setup-local-embedding-ready" className="flex items-center gap-2 text-xs text-muted-foreground">
                  <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                  {t('llmSetup.localEmbedding.ready')}
                </div>
              ) : showEmbeddingHint ? (
                <div
                  data-testid="llm-setup-embedding-row"
                  role="status"
                  className="flex flex-col gap-2.5 rounded-lg bg-secondary/55 px-3 py-2.5 text-secondary-foreground"
                >
                  <div className="flex items-start gap-2.5">
                    <Info className="mt-0.5 h-4 w-4 shrink-0 opacity-80" aria-hidden="true" />
                    <span className="flex min-w-0 flex-col gap-0.5 sm:flex-row sm:items-baseline sm:gap-2">
                      <span className="shrink-0 text-sm font-medium">{t(titleKey)}</span>
                      <span className="break-words text-xs leading-5 text-secondary-foreground/80">
                        {t(bodyKey, { model: value.selections.embedding.model })}
                      </span>
                    </span>
                  </div>
                  {!layerDisabled && (
                    <div className="flex flex-wrap items-center gap-2 pl-6">
                      {localEmbeddingState === 'downloading' ? (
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
                            onClick={() => void localEmbedding.activate()}
                            className="inline-flex h-7 items-center gap-1.5 rounded-md bg-background/80 px-2.5 text-xs font-medium text-foreground shadow-xs ring-1 ring-border/60 transition hover:bg-background disabled:opacity-60"
                          >
                            <Download className="h-3.5 w-3.5" aria-hidden="true" />
                            {failed
                              ? t('llmSetup.localEmbedding.retry')
                              : t('llmSetup.localEmbedding.enableCta')}
                          </button>
                          {failed ? (
                            <span
                              data-testid="llm-setup-local-embedding-failed"
                              className="text-xs text-destructive"
                            >
                              {t(localEmbeddingState === 'unconfirmed' ? 'llmSetup.localEmbedding.unconfirmed' : 'llmSetup.localEmbedding.failed')}
                            </span>
                          ) : null}
                        </>
                      )}
                    </div>
                  )}
                </div>
              ) : null}
            </div>
          </motion.section>
        ) : null}
      </AnimatePresence>
      <ConfirmDialog
        open={changeProvider.dialog.open}
        busy={changeProvider.dialog.busy}
        title={t('llmSetup.switchProviderTitle')}
        description={t('llmSetup.switchProviderBody')}
        cancelLabel={t('llmSetup.backToProviderConfig')}
        confirmLabel={t('llmSetup.changeProvider')}
        destructive
        onCancel={() => {
          changeProvider.dialog.onKeep();
          setProviderChooserOpen(false);
        }}
        onConfirm={changeProvider.dialog.onDiscard}
        onCloseAutoFocus={(event) => {
          if (apiKeyField.current) {
            event.preventDefault();
            apiKeyField.current.focus();
          }
        }}
      />
    </fieldset>
  );
}

export default LLMSetupStep;
