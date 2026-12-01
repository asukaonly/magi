import type { Dispatch, SetStateAction } from 'react';
import { SERVICE_NAMES, type VisibleServiceName, type ServiceName } from './llm-provider-draft';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Activity, AlertCircle, ChevronDown, Loader2, RefreshCw } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type {
  LLMModelMetadataOverride,
  LLMProviderConfig,
  LLMProviderRegistry,
} from '@/api/modules/config';
import { SelectField } from '@/components/config-forms/fields';
import {
  buildProviderWorkbenchModels,
  cloneModelOverride,
  isModelOverrideEmpty,
} from '@/components/config-forms/llm-provider-workbench-models';
import { LLMProviderModelEditor } from '@/components/config-forms/LLMProviderModelEditor';
import { LLMProviderModelListPane } from '@/components/config-forms/LLMProviderModelListPane';
import { LLMProviderTestStatus } from '@/components/config-forms/LLMProviderTestStatus';
import { Button } from '@/components/ui/button';
import { Switch } from '@/components/ui/switch';
import { cn } from '@/lib/utils';

import type { LLMValidationIssue } from './llm-form-state';

import { fieldClassName, selectTriggerClassName, selectMenuClassName } from './providerEditorStyles';
import type { LLMProviderConfigurationSectionProps } from './llm-provider-editor-types';

type SecretFieldScope = 'provider' | ServiceName;
type ServiceModelKind = 'chat' | 'embedding' | 'image';
const quietPanelClassName =
  'rounded-lg bg-[hsl(var(--settings-shell-elevated)/0.48)] shadow-[inset_0_0_0_1px_hsl(var(--settings-subnav-border)/0.16)]';

const SERVICE_MODEL_KIND: Record<VisibleServiceName, ServiceModelKind> = {
  chat: 'chat',
  embedding: 'embedding',
  image_generation: 'image',
};

const IMAGE_NATIVE_PROTOCOL_OPTIONS = [
  { label: 'OpenAI Images', value: 'openai_images' },
  { label: 'Gemini Interactions', value: 'gemini_interactions' },
  { label: 'DashScope Multimodal Image', value: 'dashscope_multimodal_image' },
  { label: 'MiniMax Image', value: 'minimax_image' },
  { label: 'Z.ai Images', value: 'zai_images' },
];

export interface ProviderSecretFieldProps {
  scope: SecretFieldScope;
  value: string;
  onChange: (value: string) => void;
  ariaLabel: string;
  placeholder?: string;
}

interface ProviderServicesEditorProps extends Pick<LLMProviderConfigurationSectionProps,
  'providerTestState' | 'providerDiscoveryState' | 'onTestProviderConnection' | 'onDiscoverProviderModels'> {
  expandedServices: Record<VisibleServiceName, boolean>;
  setExpandedServices: Dispatch<SetStateAction<Record<VisibleServiceName, boolean>>>;
  draftProvider: LLMProviderConfig;
  draftRegistry: LLMProviderRegistry;
  resolvedDraftProviderId: string;
  draftProviderId: string;
  updateDraftProvider: (update: (provider: LLMProviderConfig) => void) => void;
  draftValidationIssues: LLMValidationIssue[];
  formatValidationIssue: (issue: LLMValidationIssue) => string;
  isSettingsSurface: boolean;
  renderSecretField: (props: ProviderSecretFieldProps) => JSX.Element;
}

export function ProviderServicesEditor({
  expandedServices,
  setExpandedServices,
  draftProvider,
  draftRegistry,
  resolvedDraftProviderId,
  draftProviderId,
  updateDraftProvider,
  draftValidationIssues,
  formatValidationIssue,
  isSettingsSurface,
  renderSecretField,
  providerTestState,
  providerDiscoveryState,
  onTestProviderConnection,
  onDiscoverProviderModels,
}: ProviderServicesEditorProps) {
  const { t } = useTranslation('onboarding');
  const [serviceModelDrafts, setServiceModelDrafts] = useState<Record<VisibleServiceName, string>>({
    chat: '',
    embedding: '',
    image_generation: '',
  });
  const [selectedServiceModels, setSelectedServiceModels] = useState<Record<VisibleServiceName, string>>({
    chat: '',
    embedding: '',
    image_generation: '',
  });
  const [testPopoverService, setTestPopoverService] = useState<VisibleServiceName | null>(null);
  const [testModelByService, setTestModelByService] = useState<Record<VisibleServiceName, string>>({
    chat: '',
    embedding: '',
    image_generation: '',
  });
  const activeEditor = useRef(true);
  useEffect(() => {
    activeEditor.current = true;
    return () => { activeEditor.current = false; };
  }, []);

  const testPopoverRootRef = useRef<HTMLDivElement | null>(null);
  const draftWorkbenchModels = useMemo(
    () => (draftProvider ? buildProviderWorkbenchModels(draftRegistry, resolvedDraftProviderId, draftProvider) : []),
    [draftProvider, draftRegistry, resolvedDraftProviderId]
  );
  const serviceModelsByName = useMemo(
    () => ({
      chat: draftWorkbenchModels.filter(
        (model) => model.kinds.includes('chat') && !model.capabilities.embedding && !model.capabilities.image_output
      ),
      embedding: draftWorkbenchModels.filter((model) => model.kinds.includes('embedding')),
      image_generation: draftWorkbenchModels.filter((model) => model.kinds.includes('image')),
    }),
    [draftWorkbenchModels]
  );
  const draftTestState = providerTestState[draftProviderId] || { loading: false, error: null, result: null };
  const draftDiscoveryState = providerDiscoveryState[draftProviderId] || { loading: false, error: null };
  useEffect(() => {
    if (!testPopoverService) return;

    const handleMouseDown = (event: MouseEvent) => {
      const target = event.target as Node | null;
      if (!target) return;
      if (testPopoverRootRef.current?.contains(target)) return;
      if (target instanceof Element && target.closest('[data-select-field-menu]')) return;
      setTestPopoverService(null);
    };

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setTestPopoverService(null);
      }
    };

    document.addEventListener('mousedown', handleMouseDown);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleMouseDown);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [testPopoverService]);

  const updateDraftService = <T extends ServiceName>(serviceName: T, updater: (service: LLMProviderConfig['services'][T]) => void) => {
    updateDraftProvider((provider) => {
      updater(provider.services[serviceName]);
    });
  };

  const updateDraftModelOverride = (modelId: string, updater: (draft: LLMModelMetadataOverride) => void) => {
    updateDraftProvider((provider) => {
      const overrides = { ...(provider.model_metadata_overrides || {}) };
      const nextOverride = cloneModelOverride(overrides[modelId]);
      updater(nextOverride);
      if (isModelOverrideEmpty(nextOverride)) {
        delete overrides[modelId];
      } else {
        overrides[modelId] = nextOverride;
      }
      provider.model_metadata_overrides = overrides;
    });
  };

  const removeDraftProviderModel = (modelId: string) => {
    updateDraftProvider((provider) => {
      provider.custom_models = (provider.custom_models || []).filter((item) => item !== modelId);
      if (provider.custom_default_model === modelId) {
        provider.custom_default_model = provider.custom_models[0] || '';
      }
      const overrides = { ...(provider.model_metadata_overrides || {}) };
      delete overrides[modelId];
      provider.model_metadata_overrides = overrides;
    });
  };

  const addDraftProviderModel = (serviceName: VisibleServiceName) => {
    const modelId = serviceModelDrafts[serviceName].trim();
    if (!modelId) return;

    updateDraftProvider((provider) => {
      if (serviceName === 'embedding') {
        const overrides = { ...(provider.model_metadata_overrides || {}) };
        overrides[modelId] = {
          ...(overrides[modelId] || {}),
          capabilities: {
            ...(overrides[modelId]?.capabilities || {}),
            embedding: true,
          },
        };
        provider.model_metadata_overrides = overrides;
      } else if (serviceName === 'image_generation') {
        const overrides = { ...(provider.model_metadata_overrides || {}) };
        overrides[modelId] = {
          ...(overrides[modelId] || {}),
          capabilities: {
            ...(overrides[modelId]?.capabilities || {}),
            image_output: true,
          },
        };
        provider.model_metadata_overrides = overrides;
      } else {
        provider.custom_models = Array.from(new Set([...(provider.custom_models || []), modelId]));
        provider.custom_default_model = provider.custom_default_model || modelId;
      }
    });
    setSelectedServiceModels((current) => ({ ...current, [serviceName]: modelId }));
    setServiceModelDrafts((current) => ({ ...current, [serviceName]: '' }));
  };

  const handleDiscoverDraftModels = async (serviceName: VisibleServiceName) => {
    if (serviceName === 'image_generation') return;
    const nextModels = await onDiscoverProviderModels(draftProviderId, draftProvider);
    if (!activeEditor.current || !nextModels?.length) return;
    updateDraftProvider((provider) => {
      if (serviceName === 'embedding') {
        const overrides = { ...(provider.model_metadata_overrides || {}) };
        for (const modelId of nextModels) {
          overrides[modelId] = {
            ...(overrides[modelId] || {}),
            capabilities: {
              ...(overrides[modelId]?.capabilities || {}),
              embedding: true,
            },
          };
        }
        provider.model_metadata_overrides = overrides;
        return;
      }

      provider.custom_models = Array.from(new Set(nextModels));
      provider.custom_default_model = provider.custom_default_model || provider.custom_models[0] || '';
    });
    setSelectedServiceModels((current) => ({ ...current, [serviceName]: nextModels[0] || '' }));
  };

  const renderServiceFields = (serviceName: VisibleServiceName) => {
    const service = draftProvider.services[serviceName];
    const serviceLabel = t(`llm.providerConfiguration.serviceLabels.${serviceName}`);
    const serviceDesc = t(`llm.providerConfiguration.serviceDescriptions.${serviceName}`);
    const expanded = expandedServices[serviceName];
    const serviceModels = serviceModelsByName[serviceName];
    const selectedModelId = selectedServiceModels[serviceName] && serviceModels.some((model) => model.id === selectedServiceModels[serviceName])
      ? selectedServiceModels[serviceName]
      : serviceModels[0]?.id || '';
    const selectedModel = serviceModels.find((model) => model.id === selectedModelId);
    const canManageModels = true;
    const canDiscoverModels = serviceName !== 'image_generation';
    const canTestService = serviceName === 'chat' && service.enabled && serviceModels.length > 0;
    const selectedTestModel = testModelByService[serviceName] && serviceModels.some((model) => model.id === testModelByService[serviceName])
      ? testModelByService[serviceName]
      : serviceModels[0]?.id || '';
    const serviceModelKind = SERVICE_MODEL_KIND[serviceName];
    const serviceValidationIssues = draftValidationIssues.filter((issue) => issue.serviceName === serviceName);

    return (
      <div key={serviceName} className={cn('overflow-visible transition-[background-color,box-shadow] duration-200', quietPanelClassName)}>
        <div
          className="flex cursor-pointer items-center justify-between gap-3 rounded-lg px-4 py-3.5 transition-colors duration-200 hover:bg-[hsl(var(--settings-shell-elevated)/0.36)]"
          role="button"
          tabIndex={0}
          onClick={() => setExpandedServices((current) => ({ ...current, [serviceName]: !current[serviceName] }))}
          onKeyDown={(event) => {
            if (event.key === 'Enter' || event.key === ' ') {
              event.preventDefault();
              setExpandedServices((current) => ({ ...current, [serviceName]: !current[serviceName] }));
            }
          }}
        >
          <div className="min-w-0">
            <div className="text-sm font-semibold leading-6 text-foreground">{serviceLabel}</div>
            {expanded ? <p className="mt-1 text-[13px] leading-6 text-muted-foreground">{serviceDesc}</p> : null}
          </div>
          <div className="flex shrink-0 items-center gap-2" onClick={(event) => event.stopPropagation()}>
            {expanded ? (
              <div ref={testPopoverService === serviceName ? testPopoverRootRef : undefined} className="relative">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  aria-label={t('llm.actions.testConnection')}
                  title={t('llm.actions.testConnection')}
                  className={cn(
                    'h-8 w-8 rounded-md bg-[hsl(var(--settings-shell-elevated)/0.58)] p-0 text-muted-foreground shadow-none transition-[background-color,color] duration-200 hover:bg-[hsl(var(--settings-shell-elevated)/0.92)] hover:text-foreground',
                    testPopoverService === serviceName && 'bg-[hsl(var(--settings-shell-elevated)/0.92)] text-foreground'
                  )}
                  disabled={!canTestService}
                  onClick={() => setTestPopoverService((current) => current === serviceName ? null : serviceName)}
                >
                  <Activity className="h-4 w-4" />
                </Button>

                {testPopoverService === serviceName ? (
                  <div className="absolute right-0 top-full z-50 mt-2 w-[min(320px,calc(100vw-3rem))] space-y-3 rounded-lg border-0 bg-background p-3 shadow-[0_18px_42px_rgba(15,23,42,0.18),inset_0_0_0_1px_hsl(var(--settings-subnav-border)/0.18)]">
                    <div className="text-sm font-semibold leading-6 text-foreground">{t('llm.providerConfiguration.testTitle')}</div>
                    <label className="flex flex-col gap-2">
                      <span className="text-sm font-medium leading-6">{t('llm.providerConfiguration.testModelLabel')}</span>
                      <SelectField
                        value={selectedTestModel}
                        disabled={!serviceModels.length}
                        placeholder={t('llm.providerConfiguration.testModelEmpty')}
                        options={serviceModels.map((model) => ({ label: model.label, value: model.id }))}
                        triggerClassName={selectTriggerClassName}
                        menuClassName={selectMenuClassName}
                        onChange={(nextModel) => setTestModelByService((current) => ({ ...current, [serviceName]: nextModel }))}
                      />
                    </label>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="w-full gap-2"
                      disabled={!selectedTestModel || draftTestState.loading}
                      onClick={() => {
                        onTestProviderConnection(draftProviderId, selectedTestModel, draftProvider);
                      }}
                    >
                      {draftTestState.loading ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
                      <span>{t('llm.actions.testConnection')}</span>
                    </Button>
                    <LLMProviderTestStatus error={draftTestState.error} result={draftTestState.result} />
                  </div>
                ) : null}
              </div>
            ) : null}
            <Switch
              aria-label={serviceLabel}
              checked={Boolean(service.enabled)}
              onCheckedChange={(checked) => {
                updateDraftService(serviceName, (draft) => { draft.enabled = checked; });
                if (checked) {
                  setExpandedServices((current) => ({ ...current, [serviceName]: true }));
                }
              }}
            />
            <ChevronDown className={cn('h-4 w-4 text-muted-foreground transition', expanded && 'rotate-180')} />
          </div>
        </div>

        {expanded ? (
          <div className="space-y-4 px-4 pb-4 pt-1">
            <div className="grid gap-3 md:grid-cols-2">
              <label className="flex flex-col gap-2">
                <span className="text-sm font-medium leading-6">{t('llm.fields.apiKey')}</span>
                {renderSecretField({
                  scope: serviceName,
                  ariaLabel: `${serviceLabel} ${t('llm.fields.apiKey')}`,
                  placeholder: t('llm.providerConfiguration.inheritApiKeyPlaceholder'),
                  value: service.api_key || '',
                  onChange: (nextValue) => updateDraftService(serviceName, (draft) => { draft.api_key = nextValue; }),
                })}
              </label>
              <label className="flex flex-col gap-2">
                <span className="text-sm font-medium leading-6">{t('llm.fields.baseUrl')}</span>
                <input
                  aria-label={`${serviceLabel} ${t('llm.fields.baseUrl')}`}
                  className={fieldClassName}
                  placeholder={t('llm.providerConfiguration.inheritBaseUrlPlaceholder')}
                  value={service.base_url || ''}
                  onChange={(event) => updateDraftService(serviceName, (draft) => { draft.base_url = event.target.value; })}
                />
              </label>

              {serviceName === 'image_generation' ? (
                <>
                  <label className="flex flex-col gap-2">
                    <span className="text-sm font-medium leading-6">{t('llm.imageGenerationConnection.timeout')}</span>
                    <input
                      aria-label={t('llm.imageGenerationConnection.timeout')}
                      className={fieldClassName}
                      type="number"
                      min={1}
                      value={draftProvider.services.image_generation.timeout ?? 180}
                      onChange={(event) => {
                        const timeout = Number(event.target.value);
                        updateDraftService('image_generation', (draft) => {
                          draft.timeout = Number.isFinite(timeout) && timeout > 0 ? Math.floor(timeout) : 180;
                        });
                      }}
                    />
                  </label>
                  <label className="flex flex-col gap-2">
                    <span className="text-sm font-medium leading-6">{t('llm.providerConfiguration.nativeProtocol')}</span>
                    <SelectField
                      value={draftProvider.services.image_generation.native_protocol || ''}
                      allowEmpty
                      placeholder={t('llm.providerConfiguration.modelDefaultProtocol')}
                      options={IMAGE_NATIVE_PROTOCOL_OPTIONS}
                      triggerClassName={selectTriggerClassName}
                      menuClassName={selectMenuClassName}
                      onChange={(nextValue) => updateDraftService('image_generation', (draft) => {
                        draft.native_protocol = nextValue || null;
                      })}
                    />
                  </label>
                </>
              ) : null}
            </div>

            <div className="space-y-3 rounded-lg bg-[hsl(var(--settings-shell)/0.44)] p-3.5">
              <div className="flex flex-col gap-2 lg:flex-row lg:items-end">
                <label className="min-w-0 flex-1 flex flex-col gap-2">
                  <span className="text-sm font-medium leading-6">{t(`llm.modelKinds.${serviceModelKind}`)}</span>
                  <input
                    aria-label={`${serviceLabel} ${t('llm.fields.modelManualEntry')}`}
                    className={fieldClassName}
                    disabled={!canManageModels}
                    placeholder={t('llm.fields.modelManualEntryPlaceholder')}
                    value={serviceModelDrafts[serviceName]}
                    onChange={(event) => setServiceModelDrafts((current) => ({ ...current, [serviceName]: event.target.value }))}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter') {
                        event.preventDefault();
                        addDraftProviderModel(serviceName);
                      }
                    }}
                  />
                </label>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={!canManageModels || !serviceModelDrafts[serviceName].trim()}
                  onClick={() => addDraftProviderModel(serviceName)}
                >
                  {t('llm.actions.addModel')}
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="gap-2"
                  disabled={!canDiscoverModels || draftDiscoveryState.loading}
                  onClick={() => void handleDiscoverDraftModels(serviceName)}
                >
                  {draftDiscoveryState.loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
                  <span>{t('llm.actions.fetchModels')}</span>
                </Button>
              </div>
              {serviceValidationIssues.length > 0 ? (
                <div className="space-y-1 rounded-md bg-amber-50/75 px-3 py-2 text-xs leading-5 text-amber-900 shadow-[inset_0_0_0_1px_rgba(217,119,6,0.18)] dark:bg-amber-500/10 dark:text-amber-100 dark:shadow-[inset_0_0_0_1px_rgba(251,191,36,0.18)]">
                  {serviceValidationIssues.map((issue, index) => (
                    <p key={`${issue.code}-${issue.serviceName}-${index}`} className="flex gap-2">
                      <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      <span>{formatValidationIssue(issue)}</span>
                    </p>
                  ))}
                </div>
              ) : null}
              {draftDiscoveryState.error ? (
                <p className="text-sm text-destructive">{draftDiscoveryState.error}</p>
              ) : null}

              <div className="grid gap-3 lg:grid-cols-[minmax(220px,280px)_minmax(0,1fr)]">
                <LLMProviderModelListPane
                  models={serviceModels}
                  activeModelId={selectedModelId}
                  isSettingsSurface={isSettingsSurface}
                  onSelectedModelChange={(modelId) => setSelectedServiceModels((current) => ({ ...current, [serviceName]: modelId }))}
                />
                <LLMProviderModelEditor
                  providerId={draftProviderId}
                  model={selectedModel}
                  modelOverride={selectedModel ? draftProvider.model_metadata_overrides?.[selectedModel.id] : undefined}
                  isSettingsSurface={isSettingsSurface}
                  onProviderChange={(_providerId, updater) => updateDraftProvider(updater)}
                  onRemoveProviderModel={(_providerId, modelId) => removeDraftProviderModel(modelId)}
                  onModelOverrideChange={updateDraftModelOverride}
                />
              </div>
            </div>
          </div>
        ) : null}
      </div>
    );
  };

  return <>{SERVICE_NAMES.map(renderServiceFields)}</>;
}
