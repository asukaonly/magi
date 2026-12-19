import React, { useEffect, useMemo, useRef, useState } from 'react';
import { AlertCircle, Check, Pencil, Plus, Trash2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type { ApiFormat, LLMProviderConfig, LLMProviderRegistry } from '@/api/modules/config';
import { SelectField } from '@/components/config-forms/fields';
import { ProviderIcon } from '@/components/config-forms/provider-icons';
import { ASRProviderFields } from './ASRProviderFields';
import { TTSProviderFields } from './TTSProviderFields';
import { DiscardChangesDialog, useDiscardGuard } from '@/components/ui/discard-changes-dialog';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Switch } from '@/components/ui/switch';
import { cn } from '@/lib/utils';

import {
  cloneProvider,
  validateCustomProviderServices,
  validateLLMCustomProviderReadiness,
  type LLMValidationIssue,
} from './llm-form-state';

import { Input } from '@/components/ui/input';
import { elevatedField } from '@/components/ui/field-styles';
import { ProviderInputField, ProviderKeyField } from './ProviderFields';
import { selectTriggerClassName, selectMenuClassName } from './providerEditorStyles';
import {
  getPlanDefaultBaseUrl,
  getPlanEndpointValue,
} from '@/components/config-forms/llm-provider-plans';
import { createProviderFromTemplate, getInitialExpandedServices, SERVICE_NAMES, type VisibleServiceName } from './llm-provider-draft';
import { ProviderServicesEditor } from './ProviderServicesEditor';
import type { LLMProviderConfigurationSectionProps } from './llm-provider-editor-types';

type EditorMode = 'add' | 'edit';
const providerButtonClassName =
  'h-9 rounded-lg px-4 text-sm font-semibold shadow-[0_8px_18px_hsl(var(--primary)/0.11)] transition-[background-color,box-shadow,color] duration-200 hover:shadow-[0_10px_22px_hsl(var(--primary)/0.15)]';

const templateButtonClassName =
  'flex min-h-16 items-center gap-3 rounded-lg bg-[hsl(var(--settings-shell)/0.54)] px-3.5 py-3 text-left shadow-[inset_0_0_0_1px_hsl(var(--settings-subnav-border)/0.16)] transition-[background-color,box-shadow,transform,color] duration-200 hover:bg-[hsl(var(--settings-shell-elevated)/0.82)] hover:shadow-[inset_0_0_0_1px_hsl(var(--settings-subnav-border)/0.26),0_10px_24px_hsl(var(--shadow-color)/0.035)] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring';

const selectedTemplateButtonClassName =
  'bg-[hsl(var(--settings-nav-active)/0.54)] shadow-[inset_0_0_0_1px_hsl(var(--primary)/0.24),0_12px_26px_hsl(var(--shadow-color)/0.04)]';

const createInstanceId = (providerType: string): string => `${providerType}_${Date.now()}`;
export const LLMProviderConfigurationSection: React.FC<LLMProviderConfigurationSectionProps> = ({
  registry,
  value,
  activeProviderId,
  surface = 'onboarding',
  showSectionIntro = true,
  scenarioReferences,
  customProviderDefaults,
  onActiveProviderChange,
  onProviderChange,
  onSetProvider,
  onRemoveProvider,
  onDiscoverProviderModels,
  onResolveDraftProviderPreview,
  providerDiscoveryState,
  onTestProviderConnection,
}) => {
  const { t } = useTranslation('onboarding');
  const [dialogOpen, setDialogOpen] = useState(false);
  const editorTrigger = useRef<HTMLButtonElement | null>(null);
  const addButton = useRef<HTMLButtonElement>(null);
  const [editorMode, setEditorMode] = useState<EditorMode>('add');
  const [editingProviderId, setEditingProviderId] = useState('');
  const [selectedTemplateId, setSelectedTemplateId] = useState('');
  const [draftProvider, setDraftProvider] = useState<LLMProviderConfig | null>(null);
  const [expandedServices, setExpandedServices] = useState(() => getInitialExpandedServices());
  const [editorRevision, setEditorRevision] = useState(0);
  const initialDraft = useRef<LLMProviderConfig | null>(null);
  const [pendingModelService, setPendingModelService] = useState<VisibleServiceName | null>(null);
  const discard = useDiscardGuard({
    scope: String(editorRevision),
    dirty: () => pendingModelService !== null || JSON.stringify(initialDraft.current) !== JSON.stringify(draftProvider),
  });
  const [draftPreviewRegistry, setDraftPreviewRegistry] = useState<LLMProviderRegistry | null>(null);
  const draftPreviewRequestRef = useRef(0);
  const isSettingsSurface = surface === 'settings';

  const providerTemplates = useMemo(
    () =>
      registry.providers.filter(
        (provider) => provider.source !== 'custom' && provider.id === (provider.provider_type || provider.id)
      ),
    [registry.providers]
  );

  const providerItems = useMemo(
    () =>
      Object.entries(value.providers).sort(([, left], [, right]) => {
        if (left.enabled === right.enabled) {
          return (left.display_name || left.provider_type).localeCompare(right.display_name || right.provider_type);
        }
        return left.enabled ? -1 : 1;
      }),
    [value.providers]
  );

  const draftProviderId = editorMode === 'edit' && editingProviderId
    ? editingProviderId
    : (draftProvider?.provider_type === 'custom' ? 'custom' : draftProvider?.provider_type || selectedTemplateId || 'custom');
  const draftPreviewProviderId = editorMode === 'edit' && editingProviderId
    ? editingProviderId
    : `__draft_preview__${draftProvider?.provider_type || selectedTemplateId || 'custom'}`;
  const draftRegistry = draftPreviewRegistry || registry;
  const resolvedDraftProviderId = draftPreviewRegistry ? draftPreviewProviderId : draftProviderId;
  const activeProviderMeta = draftProvider?.provider_type === 'custom'
    ? undefined
    : draftRegistry.providers.find((provider) => provider.id === resolvedDraftProviderId)
      || draftRegistry.providers.find((provider) => provider.id === draftProvider?.provider_type);
  const baseDraftProviderMeta = draftProvider?.provider_type === 'custom'
    ? undefined
    : registry.providers.find((provider) => provider.id === draftProvider?.provider_type);
  const draftProviderPlans = baseDraftProviderMeta?.plans || activeProviderMeta?.plans || [];
  const draftProviderPlan = draftProviderPlans.find((plan) => plan.id === draftProvider?.provider_plan);
  const draftProviderPlanRestrictsBackground = Boolean(
    draftProviderPlan?.allowed_scenarios &&
    !draftProviderPlan.allowed_scenarios.includes('memory_summarizer')
  );
  const draftProviderPlanEndpoints = draftProviderPlan?.endpoints || [];
  const validationIssues = useMemo(() => validateLLMCustomProviderReadiness(value), [value]);
  const providerIssuesById = useMemo(() => {
    const issueMap = new Map<string, LLMValidationIssue[]>();
    for (const issue of validationIssues) {
      const existing = issueMap.get(issue.providerId) || [];
      existing.push(issue);
      issueMap.set(issue.providerId, existing);
    }
    return issueMap;
  }, [validationIssues]);
  const draftValidationIssues = useMemo(
    () => validateCustomProviderServices(draftProvider || undefined, draftProviderId),
    [draftProvider, draftProviderId]
  );
  // Builtin / template providers are cloud services that need an API key, so
  // an enabled chat service must carry one before save. Custom providers are
  // left to their existing model-based validation only — they may point at a
  // local / keyless endpoint, and the meta default (required:true) would
  // otherwise over-block those legitimate setups.
  const draftApiKeyMissing = useMemo(() => {
    if (!draftProvider) return false;
    if (draftProvider.provider_type === 'custom') return false;
    const chat = draftProvider.services?.chat;
    if (!chat?.enabled) return false;
    const apiKeyRequired = activeProviderMeta?.fields?.api_key?.required !== false;
    if (!apiKeyRequired) return false;
    const key = (chat.api_key || draftProvider.api_key || '').trim();
    return key.length === 0;
  }, [draftProvider, activeProviderMeta]);
  const saveDraftDisabled = pendingModelService !== null || draftValidationIssues.length > 0 || draftApiKeyMissing;

  const formatValidationIssue = (issue: LLMValidationIssue): string => {
    const serviceLabel = t(`llm.providerConfiguration.serviceLabels.${issue.serviceName}`);
    if (issue.code === 'customScenarioModelMissing' && issue.scenario && issue.model) {
      return t('llm.validation.customScenarioModelMissing', {
        provider: issue.providerName,
        scenario: t(`llm.scenarios.${issue.scenario}.title`),
        model: issue.model,
        service: serviceLabel,
      });
    }
    return t('llm.validation.customServiceModelRequired', {
      provider: issue.providerName,
      service: serviceLabel,
    });
  };

  const resetEditorState = (provider: LLMProviderConfig) => {
    initialDraft.current = provider;
    setDraftProvider(provider);
    setPendingModelService(null);
    setExpandedServices(getInitialExpandedServices(provider));
    setEditorRevision((revision) => revision + 1);
  };

  useEffect(() => {
    if (!dialogOpen || !draftProvider) {
      draftPreviewRequestRef.current += 1;
      setDraftPreviewRegistry(null);
      return;
    }

    const requestId = draftPreviewRequestRef.current + 1;
    draftPreviewRequestRef.current = requestId;
    setDraftPreviewRegistry(null);

    const timeoutId = window.setTimeout(() => {
      void (async () => {
        try {
          const previewRegistry = await onResolveDraftProviderPreview(draftPreviewProviderId, draftProvider);
          if (draftPreviewRequestRef.current !== requestId) {
            return;
          }
          setDraftPreviewRegistry(previewRegistry);
        } catch {
          if (draftPreviewRequestRef.current !== requestId) {
            return;
          }
          setDraftPreviewRegistry(null);
        }
      })();
    }, 120);

    return () => {
      window.clearTimeout(timeoutId);
    };
  }, [dialogOpen, draftPreviewProviderId, draftProvider, onResolveDraftProviderPreview]);

  const openAddDialog = (event: React.MouseEvent<HTMLButtonElement>) => {
    editorTrigger.current = event.currentTarget;
    const firstTemplate = providerTemplates[0] || null;
    const nextTemplateId = firstTemplate?.id || 'custom';
    const nextProvider = createProviderFromTemplate(firstTemplate, customProviderDefaults, t('llm.customProviderDefaultName'));
    setEditorMode('add');
    setEditingProviderId('');
    setSelectedTemplateId(nextTemplateId);
    resetEditorState(nextProvider);
    setDialogOpen(true);
  };

  const openEditDialog = (providerId: string, trigger: HTMLButtonElement) => {
    const provider = value.providers[providerId];
    if (!provider) return;
    editorTrigger.current = trigger;
    setEditorMode('edit');
    setEditingProviderId(providerId);
    setSelectedTemplateId(provider.provider_type);
    const nextProvider = cloneProvider(provider);
    resetEditorState(nextProvider);
    setDialogOpen(true);
  };

  const handleTemplateChange = (templateId: string) => {
    if (templateId === selectedTemplateId) return;
    discard.request(() => {
      setSelectedTemplateId(templateId);
      const template = templateId === 'custom' ? null : providerTemplates.find((provider) => provider.id === templateId) || null;
      resetEditorState(createProviderFromTemplate(template, customProviderDefaults, t('llm.customProviderDefaultName')));
    });
  };

  const updateDraftProvider = (updater: (provider: LLMProviderConfig) => void) => {
    setDraftProvider((current) => {
      const next = cloneProvider(current || undefined);
      updater(next);
      return next;
    });
  };

  const handleDraftProviderPlanChange = (planId: string) => {
    const selectedPlan = draftProviderPlans.find((plan) => plan.id === planId);
    const defaultBaseUrl = getPlanDefaultBaseUrl(selectedPlan, baseDraftProviderMeta?.default_base_url || '');
    updateDraftProvider((provider) => {
      provider.provider_plan = planId || null;
      provider.base_url = defaultBaseUrl;
      provider.services.chat.base_url = '';
      provider.services.embedding.base_url = '';
      provider.services.image_generation.base_url = '';

      if (!planId) {
        provider.services.embedding.enabled = Boolean(baseDraftProviderMeta?.resolved_embedding_models?.length);
        provider.services.image_generation.enabled = false;
        return;
      }

      if (selectedPlan?.embedding_models !== undefined && selectedPlan.embedding_models !== null) {
        provider.services.embedding.enabled = selectedPlan.embedding_models.length > 0;
      }
      if (selectedPlan?.image_generation_models !== undefined && selectedPlan.image_generation_models !== null) {
        provider.services.image_generation.enabled = selectedPlan.image_generation_models.length > 0;
      }
    });
  };

  const handleDraftProviderPlanEndpointChange = (endpointId: string) => {
    const selectedEndpoint = draftProviderPlan?.endpoints?.find((endpoint) => endpoint.id === endpointId);
    if (!selectedEndpoint) {
      return;
    }
    updateDraftProvider((provider) => {
      provider.base_url = selectedEndpoint.base_url;
      provider.services.chat.base_url = '';
      provider.services.embedding.base_url = '';
      provider.services.image_generation.base_url = '';
    });
  };

  const closeEditor = () => {
    setDialogOpen(false);
    setDraftProvider(null);
    initialDraft.current = null;
  };
  const requestClose = () => discard.request(closeEditor);

  const saveDraftProvider = () => {
    if (!draftProvider || pendingModelService !== null) return;
    if (draftValidationIssues.length > 0) {
      setExpandedServices((current) => {
        const next = { ...current };
        for (const issue of draftValidationIssues) {
          next[issue.serviceName] = true;
        }
        return next;
      });
      return;
    }
    if (draftApiKeyMissing) {
      // Surface the chat service so the empty API-key field is visible.
      setExpandedServices((current) => ({ ...current, chat: true }));
      return;
    }
    const providerId = editorMode === 'edit' && editingProviderId
      ? editingProviderId
      : createInstanceId(draftProvider.provider_type || 'custom');
    onSetProvider(providerId, draftProvider);
    onActiveProviderChange(providerId);
    closeEditor();
  };

  const removeProvider = (providerId: string) => {
    onRemoveProvider(providerId);
    if (activeProviderId === providerId) {
      const nextId = Object.keys(value.providers).find((candidate) => candidate !== providerId) || '';
      onActiveProviderChange(nextId);
    }
  };

  return (
    <section
      data-testid="llm-provider-configuration-section"
      className={cn('flex min-h-0 flex-1 flex-col space-y-4', isSettingsSurface && 'space-y-5')}
    >
      {showSectionIntro ? (
        <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div className="space-y-1.5">
            <h3 className="text-lg font-semibold text-foreground sm:text-xl">{t('llm.providerConfiguration.title')}</h3>
            <p className="max-w-2xl text-sm leading-6 text-muted-foreground">{t('llm.providerConfiguration.desc')}</p>
          </div>
          <Button ref={addButton} type="button" onClick={openAddDialog} className={cn(providerButtonClassName, 'gap-2 self-start')}>
            <Plus className="h-4 w-4" />
            <span>{t('llm.providerConfiguration.addProvider')}</span>
          </Button>
        </div>
      ) : null}

      {!showSectionIntro && providerItems.length > 0 ? (
        <div className="flex justify-end">
          <Button ref={addButton} type="button" onClick={openAddDialog} className={cn(providerButtonClassName, 'gap-2')}>
            <Plus className="h-4 w-4" />
            <span>{t('llm.providerConfiguration.addProvider')}</span>
          </Button>
        </div>
      ) : null}

      <div data-testid="llm-provider-list-pane" className="min-h-0 flex-1 space-y-3 overflow-y-auto">
        {providerItems.length === 0 ? (
          <div className="flex min-h-[260px] flex-col items-center justify-center rounded-xl bg-[hsl(var(--settings-shell-elevated)/0.42)] px-6 text-center shadow-[inset_0_0_0_1px_hsl(var(--settings-subnav-border)/0.16)]">
            <div className="text-base font-semibold leading-7 text-foreground">{t('llm.providerConfiguration.emptyTitle')}</div>
            <p className="mt-2 max-w-md text-sm leading-6 text-muted-foreground">{t('llm.providerConfiguration.emptyDesc')}</p>
            <Button type="button" onClick={openAddDialog} className={cn(providerButtonClassName, 'mt-5 gap-2')}>
              <Plus className="h-4 w-4" />
              <span>{t('llm.providerConfiguration.addProvider')}</span>
            </Button>
          </div>
        ) : (
          providerItems.map(([providerId, provider]) => {
            const providerMeta = provider.provider_type === 'custom'
              ? undefined
              : registry.providers.find((item) => item.id === provider.provider_type);
            const references = scenarioReferences[providerId] || [];
            const providerIssues = providerIssuesById.get(providerId) || [];
            const serviceLabels = SERVICE_NAMES
              .filter((serviceName) => provider.services[serviceName]?.enabled)
              .map((serviceName) => t(`llm.providerConfiguration.serviceLabels.${serviceName}`));
            return (
              <div
                key={providerId}
                data-testid={`llm-provider-row-${providerId}`}
                className={cn(
                  'group grid gap-5 rounded-xl bg-[hsl(var(--settings-shell-elevated)/0.54)] p-5 shadow-[0_18px_48px_hsl(var(--shadow-color)/0.04)] transition-[background-color,box-shadow] duration-200 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center',
                  providerId === activeProviderId
                    ? 'bg-[hsl(var(--settings-shell-elevated)/0.88)] shadow-[0_18px_48px_hsl(var(--shadow-color)/0.055)]'
                    : 'hover:bg-[hsl(var(--settings-shell-elevated)/0.76)] hover:shadow-[0_18px_48px_hsl(var(--shadow-color)/0.05)]'
                )}
              >
                <button
                  type="button"
                  className="flex min-w-0 flex-1 items-start gap-3 text-left focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                  onClick={() => onActiveProviderChange(providerId)}
                >
                  <ProviderIcon
                    providerId={provider.provider_type}
                    iconName={providerMeta?.icon || (provider.provider_type === 'custom' ? 'custom' : undefined)}
                    displayName={provider.display_name || providerMeta?.display_name || providerId}
                  />
                  <span className="min-w-0 space-y-1">
                    <span className="block truncate text-[15px] font-semibold leading-6 text-foreground">
                      {provider.display_name || providerMeta?.display_name || providerId}
                    </span>
                    <span className="flex flex-wrap gap-1.5 pt-1">
                      {serviceLabels.map((label) => (
                        <span key={label} className="rounded-md bg-[hsl(var(--settings-shell)/0.72)] px-2 py-1 text-[12px] leading-4 text-[hsl(var(--foreground)/0.62)]">
                          {label}
                        </span>
                      ))}
                    </span>
                    {references.length > 0 ? (
                      <span className="block text-[13px] leading-6 text-muted-foreground">
                        {t('llm.providerConfiguration.referencedBy')}: {references.map((scenario) => t(`llm.scenarios.${scenario}.title`)).join(' / ')}
                      </span>
                    ) : null}
                    {providerIssues.length > 0 ? (
                      <span className="block text-[13px] leading-6 text-amber-700 dark:text-amber-300">
                        {formatValidationIssue(providerIssues[0])}
                      </span>
                    ) : null}
                  </span>
                </button>
                <div className="flex shrink-0 flex-wrap items-center gap-2 sm:justify-end">
                  <div className="inline-flex items-center gap-2 rounded-lg bg-[hsl(var(--settings-shell)/0.58)] px-3 py-2 text-sm shadow-[inset_0_0_0_1px_hsl(var(--settings-subnav-border)/0.14)]">
                    <span className="text-muted-foreground">{t('llm.fields.enabled')}</span>
                    <Switch
                      aria-label={t('llm.fields.enabled')}
                      checked={provider.enabled}
                      onCheckedChange={(checked) => onProviderChange(providerId, (draft) => { draft.enabled = checked; })}
                    />
                  </div>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-9 rounded-lg px-3 text-[hsl(var(--foreground)/0.74)] transition-[background-color,color] duration-200 hover:bg-[hsl(var(--settings-shell-elevated)/0.78)] hover:text-foreground"
                    onClick={(event) => openEditDialog(providerId, event.currentTarget)}
                  >
                    <Pencil className="h-4 w-4" />
                    <span>{t('llm.providerConfiguration.editProvider')}</span>
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-9 rounded-lg px-3 text-destructive/70 transition-[background-color,color] duration-200 hover:bg-destructive/10 hover:text-destructive"
                    onClick={() => removeProvider(providerId)}
                  >
                    <Trash2 className="h-4 w-4" />
                    <span>{t('llm.providerConfiguration.deleteProvider')}</span>
                  </Button>
                </div>
              </div>
            );
          })
        )}
      </div>

      <Dialog open={dialogOpen} onOpenChange={(open) => { if (!open) requestClose(); }}>
        <DialogContent
          // The ensuing native mouse down must not blur the discard dialog's initial action.
          onPointerDownOutside={(event) => event.detail.originalEvent.preventDefault()}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            // Saving the first provider removes the empty-state trigger.
            const trigger = editorTrigger.current;
            const target = trigger?.isConnected ? trigger : addButton.current;
            target?.focus({ preventScroll: true });
          }}
          className="flex max-h-[88dvh] max-w-5xl flex-col overflow-hidden rounded-xl border-0 bg-[hsl(var(--settings-shell-elevated))] p-0 shadow-[0_26px_86px_hsl(var(--shadow-color)/0.18),inset_0_0_0_1px_hsl(var(--settings-subnav-border)/0.22)]"
        >
          <DialogHeader className="shrink-0 px-7 pb-5 pt-7">
            <DialogTitle className="text-[20px] font-semibold leading-7 tracking-normal text-foreground">
              {editorMode === 'add'
                ? t('llm.providerConfiguration.addProvider')
                : t('llm.providerConfiguration.editProvider')}
            </DialogTitle>
            <DialogDescription className="max-w-2xl text-sm leading-6 text-muted-foreground">{t('llm.providerConfiguration.editorDesc')}</DialogDescription>
          </DialogHeader>

          <div className="min-h-0 flex-auto scroll-py-8 space-y-7 overflow-y-auto px-7 pb-7">
            {editorMode === 'add' ? (
              <div className="space-y-3">
                <div className="text-sm font-semibold leading-6 text-foreground">{t('llm.providerConfiguration.providerTemplate')}</div>
                <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                  {providerTemplates.map((provider) => (
                    <button
                      key={provider.id}
                      type="button"
                      onClick={() => handleTemplateChange(provider.id)}
                      className={cn(
                        templateButtonClassName,
                        selectedTemplateId === provider.id && selectedTemplateButtonClassName
                      )}
                    >
                      <ProviderIcon providerId={provider.provider_type || provider.id} iconName={provider.icon} displayName={provider.display_name || provider.id} />
                      <span className="min-w-0 flex-1 truncate text-[15px] font-semibold leading-6 text-foreground">{provider.display_name || provider.id}</span>
                      {selectedTemplateId === provider.id ? (
                        <span className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-background/80 text-primary shadow-[inset_0_0_0_1px_hsl(var(--primary)/0.16)]">
                          <Check className="h-4 w-4" />
                        </span>
                      ) : null}
                    </button>
                  ))}
                  <button
                    type="button"
                    onClick={() => handleTemplateChange('custom')}
                    className={cn(
                      templateButtonClassName,
                      selectedTemplateId === 'custom' && selectedTemplateButtonClassName
                    )}
                  >
                    <ProviderIcon providerId="custom" iconName="custom" displayName={t('llm.providerConfiguration.providerKinds.custom')} />
                    <span className="min-w-0 flex-1 truncate text-[15px] font-semibold leading-6 text-foreground">{t('llm.providerConfiguration.providerKinds.custom')}</span>
                    {selectedTemplateId === 'custom' ? (
                      <span className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-background/80 text-primary shadow-[inset_0_0_0_1px_hsl(var(--primary)/0.16)]">
                        <Check className="h-4 w-4" />
                      </span>
                    ) : null}
                  </button>
                </div>
              </div>
            ) : null}

            {draftProvider ? (
              <>
                {draftValidationIssues.length > 0 ? (
                  <div className="space-y-1 rounded-lg bg-amber-50/75 px-3 py-2.5 text-xs leading-5 text-amber-900 shadow-[inset_0_0_0_1px_rgba(217,119,6,0.18)] dark:bg-amber-500/10 dark:text-amber-100 dark:shadow-[inset_0_0_0_1px_rgba(251,191,36,0.18)]">
                    {draftValidationIssues.map((issue, index) => (
                      <p key={`${issue.code}-${issue.serviceName}-${index}`} className="flex gap-2">
                        <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                        <span>{formatValidationIssue(issue)}</span>
                      </p>
                    ))}
                  </div>
                ) : null}

                <div className="space-y-3">
                  <div className="grid gap-3 md:grid-cols-2">
                    <label className="flex flex-col gap-2">
                      <span className="text-sm font-medium leading-6">{t('llm.fields.displayName')}</span>
                      <Input
                        density="comfortable"
                        aria-label={t('llm.fields.displayName')}
                        className={elevatedField}
                        value={draftProvider.display_name || ''}
                        onChange={(event) => updateDraftProvider((provider) => { provider.display_name = event.target.value; })}
                      />
                    </label>
                    {draftProvider.provider_type === 'custom' ? (
                      <label className="flex flex-col gap-2">
                        <span className="text-sm font-medium leading-6">{t('llm.fields.apiFormat')}</span>
                        <SelectField
                          value={draftProvider.api_format || 'openai'}
                          allowEmpty={false}
                          options={(registry.custom_provider?.fields?.api_format?.options || ['openai', 'anthropic']).map((option) => ({
                            label: t(`llm.apiFormatOptions.${option}`),
                            value: option,
                          }))}
                          triggerClassName={selectTriggerClassName}
                          menuClassName={selectMenuClassName}
                          onChange={(nextValue) => updateDraftProvider((provider) => { provider.api_format = nextValue as ApiFormat; })}
                        />
                      </label>
                    ) : draftProviderPlans.length > 0 ? (
                      <label className="flex flex-col gap-2">
                        <span className="text-sm font-medium">{t('llm.fields.providerPlan')}</span>
                        <SelectField
                          value={draftProvider.provider_plan || ''}
                          allowEmpty
                          placeholder={t('llm.providerPlans.default')}
                          options={draftProviderPlans.map((plan) => ({
                            label: plan.display_name || plan.id,
                            value: plan.id,
                          }))}
                          onChange={handleDraftProviderPlanChange}
                        />
                        {draftProviderPlanRestrictsBackground ? (
                          <span className="block text-xs leading-5 text-amber-700 dark:text-amber-300">
                            {t('llm.providerPlans.backgroundNotice')}
                          </span>
                        ) : null}
                      </label>
                    ) : null}
                    {draftProvider.provider_type !== 'custom' && draftProviderPlanEndpoints.length > 0 ? (
                      <label className="flex flex-col gap-2">
                        <span className="text-sm font-medium">{t('llm.fields.providerEndpoint')}</span>
                        <SelectField
                          value={getPlanEndpointValue(draftProviderPlan, draftProvider.base_url)}
                          allowEmpty={false}
                          placeholder={t('llm.providerPlans.customEndpoint')}
                          options={draftProviderPlanEndpoints.map((endpoint) => ({
                            label: endpoint.label || endpoint.country || endpoint.id,
                            value: endpoint.id,
                          }))}
                          onChange={handleDraftProviderPlanEndpointChange}
                        />
                      </label>
                    ) : null}
                  </div>
                  <div className="grid gap-3 md:grid-cols-2">
                    <ProviderKeyField
                      key={editorRevision}
                      label={t('llm.fields.apiKey')}
                      value={draftProvider.api_key || ''}
                      onChange={(nextValue) => updateDraftProvider((provider) => { provider.api_key = nextValue; })}
                    />
                    <ProviderInputField
                      label={t('llm.fields.baseUrl')}
                      placeholder={activeProviderMeta?.default_base_url || ''}
                      value={draftProvider.base_url || ''}
                      onChange={(event) => updateDraftProvider((provider) => { provider.base_url = event.target.value; })}
                    />
                  </div>
                  <p className="text-[13px] leading-6 text-muted-foreground">
                    {t('llm.providerConfiguration.providerConnectionHint')}
                  </p>
                </div>

                <div key={editorRevision} className="space-y-3">
                  <div className="text-sm font-semibold leading-6 text-foreground">{t('llm.providerConfiguration.servicesTitle')}</div>
                  <ProviderServicesEditor
                    onPendingModelChange={setPendingModelService}
                    expandedServices={expandedServices}
                    setExpandedServices={setExpandedServices}
                    draftProvider={draftProvider}
                    draftRegistry={draftRegistry}
                    resolvedDraftProviderId={resolvedDraftProviderId}
                    draftProviderId={draftProviderId}
                    updateDraftProvider={updateDraftProvider}
                    draftValidationIssues={draftValidationIssues}
                    formatValidationIssue={formatValidationIssue}
                    isSettingsSurface={isSettingsSurface}
                    providerDiscoveryState={providerDiscoveryState}
                    onTestProviderConnection={onTestProviderConnection}
                    onDiscoverProviderModels={onDiscoverProviderModels}
                  />
                  <ASRProviderFields value={draftProvider.services.asr} onChange={(value) => updateDraftProvider((provider) => { provider.services.asr = value; })} />
                  <TTSProviderFields value={draftProvider.services.tts} onChange={(value) => updateDraftProvider((provider) => { provider.services.tts = value; })} />
                </div>
              </>
            ) : null}
          </div>

          <DialogFooter className="shrink-0 flex-col items-stretch gap-2 border-transparent bg-[hsl(var(--settings-shell-elevated)/0.96)] px-7 py-5 shadow-[0_-18px_36px_hsl(var(--shadow-color)/0.035)] sm:flex-row sm:items-center sm:justify-end">
            {pendingModelService ? (
              <p role="status" className="mr-auto min-w-0 wrap-anywhere text-[13px] leading-6 text-muted-foreground">
                {t('llm.validation.pendingModel', {
                  service: t(`llm.providerConfiguration.serviceLabels.${pendingModelService}`),
                })}
              </p>
            ) : draftApiKeyMissing ? (
              <p className="mr-auto min-w-0 wrap-anywhere text-[13px] leading-6 text-destructive">
                {t('llm.validation.apiKeyRequired', {
                  provider: draftProvider?.display_name || draftProviderId,
                })}
              </p>
            ) : null}
            <Button
              type="button"
              variant="ghost"
              className="h-10 rounded-lg px-5 text-[hsl(var(--foreground)/0.72)] transition-[background-color,color] duration-200 hover:bg-[hsl(var(--settings-shell)/0.7)] hover:text-foreground"
              onClick={requestClose}
            >
              {t('common.cancel')}
            </Button>
            <Button type="button" onClick={saveDraftProvider} disabled={saveDraftDisabled} className={cn(providerButtonClassName, 'px-5')}>
              {t('llm.providerConfiguration.saveProvider')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <DiscardChangesDialog {...discard.dialog} />
    </section>
  );
};
