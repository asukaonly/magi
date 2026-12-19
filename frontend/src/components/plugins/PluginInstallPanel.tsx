import { isExtensionFieldVisible, validateDynamicConfigValue } from '@/components/config-forms/dynamic-config-specs';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';

import type { ExtensionFieldSpec, PluginInstallPlan } from '@/api/modules/plugins';
import { sourcesApi } from '@/api/modules/sources';
import { hasCalendarSelection } from '@/utils/calendar-selection';
import PluginSettingsCustomBlocks from '@/components/settings/PluginSettingsCustomBlocks';
import PluginSettingsFields from '@/components/settings/PluginSettingsFields';
import { PluginIcon } from '@/components/plugins/PluginIcon';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';

import { usePluginInstallPanelStore } from '../../stores/pluginInstallPanel';
import { usePluginInstallFlow, type InstallStepId } from '../../hooks/usePluginInstallFlow';
import { InstallStepper } from './InstallStepper';
import { PluginRegistryPlanReview } from './PluginRegistryPlanReview';
import { FirstContextConnectionFields } from './FirstContextConnectionFields';
import { Button } from '@/components/ui/button';
import { dispatchAppEvent } from '@/constants/events';
import { localizedPluginText } from '@/utils/plugin-display-groups';
import { SourceSyncIssue } from '@/components/sources/SourceSyncIssue';
import { sourceSyncRecovery } from '@/utils/source-sync-recovery';

/** "netease-music" → "Netease Music" — fallback when no name is provided. */
function humanizePluginId(pluginId: string): string {
  return pluginId
    .split(/[-_]/)
    .filter(Boolean)
    .map((s) => s.charAt(0).toUpperCase() + s.slice(1))
    .join(' ');
}


/**
 * Seed the form state from each field's `default` (PluginSettingsFields does not
 * seed defaults itself — PluginActivationDialog does this via seedValues). Without
 * this, a field whose visibility depends on another field's default value never
 * appears, and the required-gate would read undefined for defaulted fields.
 */
const seedFieldValues = (
  fields: ExtensionFieldSpec[],
): Record<string, unknown> => {
  const seed: Record<string, unknown> = {};
  for (const field of fields) {
    if (field.default !== undefined && field.default !== null) {
      seed[field.key] = field.default;
    }
  }
  return seed;
};

/**
 * The single, MainLayout-mounted modal that runs the honest plugin-connect flow.
 * Opened from shared product entry points via usePluginInstallPanelStore; drives the
 * usePluginInstallFlow state machine and renders, per phase:
 *   - awaiting_fields → the field form (reused PluginSettingsFields + required gate)
 *   - loading / running / done → the InstallStepper with dynamic labels
 *   - unsupported → an honest "can't one-click connect yet" message (no silent no-op)
 *   - error → recovery guidance or a retry action
 */
export function PluginInstallPanel(): JSX.Element | null {
  const { t, i18n } = useTranslation('onboarding');
  const open = usePluginInstallPanelStore((s) => s.open);
  const pluginId = usePluginInstallPanelStore((s) => s.pluginId);
  const pluginName = usePluginInstallPanelStore((s) => s.pluginName);
  const pluginIcon = usePluginInstallPanelStore((s) => s.pluginIcon);
  const sourceScope = usePluginInstallPanelStore((s) => s.sourceScope);
  const installMode = usePluginInstallPanelStore((s) => s.installMode);
  const panelContext = usePluginInstallPanelStore((s) => s.context);
  const closePanel = usePluginInstallPanelStore((s) => s.closePanel);
  const onDone = usePluginInstallPanelStore((s) => s.onDone);
  const isFirstContext = panelContext === 'first_context';
  const isHistoryImport = panelContext === 'history_import';
  const isSourceMarketplace = panelContext === 'source_marketplace' || panelContext === 'manual_source';

  const [consented, setConsented] = useState(false);
  const [registryRefreshKey, setRegistryRefreshKey] = useState(0);
  const [approvedPlan, setApprovedPlan] = useState<PluginInstallPlan | null>(null);
  const matchingPlan = approvedPlan?.target_id === pluginId && !approvedPlan.update ? approvedPlan : null;
  const entryMeta = matchingPlan?.changes.find(change => change.entry.plugin_id === pluginId)?.entry;

  const handleRegistryChanged = useCallback(() => {
    setConsented(false);
    setApprovedPlan(null);
    setRegistryRefreshKey((value) => value + 1);
    toast.error(t('app:settings.marketplace.feedback.registryChanged'));
  }, [t]);

  // In install mode, hold the connect flow until the user accepts the plugin's
  // declared capabilities (mirrors the marketplace's consent dialog). The flow
  // stays idle while pluginId is null, so installs never run unseen.
  const flowActive = open && (
    !installMode
    || (consented && Boolean(matchingPlan?.fingerprint))
  );
  const flow = usePluginInstallFlow(
    flowActive ? pluginId : null,
    installMode,
    panelContext,
    matchingPlan?.fingerprint ?? null,
    handleRegistryChanged,
  );
  const [values, setValues] = useState<Record<string, unknown>>({});
  const doneFiredRef = useRef(false);

  // Reset the consent gate + fetched metadata whenever the panel closes.
  useEffect(() => {
    if (!open) {
      setConsented(false);
      setApprovedPlan(null);
      setRegistryRefreshKey(0);
    }
  }, [open]);

  useEffect(() => {
    doneFiredRef.current = false;
  }, [pluginId]);

  // Fire the entry point's onDone exactly once when the flow succeeds (`done`).
  // Reset the guard when the panel closes so a later open can fire again.
  useEffect(() => {
    if (!open) {
      doneFiredRef.current = false;
      return;
    }
    if (flow.phase === 'done' && !doneFiredRef.current) {
      doneFiredRef.current = true;
      // The installed/connected plugin set just changed — let every suggestion
      // surface re-evaluate so this plugin stops being suggested.
      dispatchAppEvent.pluginsChanged();
      onDone?.({
        pluginId: pluginId ?? '',
        connectionId: flow.connectionId,
        sourceName: flow.sourceName ?? undefined,
        firstContextCount: isFirstContext
          ? flow.syncedCount ?? flow.memoryCount ?? flow.memoryTotalCount ?? null
          : undefined,
      });
    }
  }, [
    open,
    flow.phase,
    flow.connectionId,
    flow.memoryCount,
    flow.memoryTotalCount,
    flow.sourceName,
    flow.syncedCount,
    isFirstContext,
    onDone,
    pluginId,
  ]);

  const picker = flow.calendarSelection;
  const fieldSpecs = useMemo(() => flow.flow?.fields ?? [], [flow.flow?.fields]);

  // Seed field defaults once the flow surfaces a field form; reset on close.
  useEffect(() => {
    if (!open) {
      setValues({});
      return;
    }
    if (flow.phase === 'awaiting_fields') {
      setValues(picker ? { [picker.value_key]: [] } : seedFieldValues(fieldSpecs));
    }
  }, [open, flow.phase, fieldSpecs, picker]);

  const handleFieldChange = useCallback((key: string, nextValue: unknown) => {
    setValues((prev) => ({ ...prev, [key]: nextValue }));
  }, []);

  const allRequiredSatisfied = useMemo(
    () => picker ? hasCalendarSelection(values[picker.value_key]) : fieldSpecs.every((field) => !isExtensionFieldVisible(field, values) || validateDynamicConfigValue(field, values[field.key]) === null),
    [fieldSpecs, values, picker],
  );

  const name = pluginName || (
    entryMeta
      ? localizedPluginText(entryMeta.name, entryMeta.name_i18n, i18n.language)
      : pluginId
        ? humanizePluginId(pluginId)
        : ''
  );
  const icon = pluginIcon || entryMeta?.icon || '';
  const scope = sourceScope ? localizedPluginText(sourceScope.en ?? '', sourceScope, i18n.language) : '';
  const syncStep = flow.steps.find((step) => step.id === 'sync');
  const memoryStep = flow.steps.find((step) => step.id === 'memory');
  const memoryInputCount = isFirstContext ? flow.memoryCount : flow.memoryTotalCount;
  const memoryHasNoNewRecords = memoryStep?.status === 'done' && memoryInputCount === 0;
  const syncedRawCount = flow.syncedRawCount ?? 0;
  const rawRecordsRead = syncedRawCount > 0;

  const syncProgressDetail = useMemo(() => {
    if (flow.syncDeferred) {
      return t('pluginInstallPanel.syncBackground');
    }
    if (flow.syncedCount != null) {
      if (flow.syncedCount === 0) {
        return rawRecordsRead
          ? t('pluginInstallPanel.syncedRawOnly', { count: syncedRawCount })
          : t('pluginInstallPanel.syncedEmpty');
      }
      return t('pluginInstallPanel.syncedCount', { count: flow.syncedCount });
    }
    if (syncStep?.status === 'running') {
      return isFirstContext ? undefined : t('pluginInstallPanel.syncWaiting');
    }
    return undefined;
  }, [flow.syncDeferred, flow.syncedCount, rawRecordsRead, syncedRawCount, syncStep?.status, isFirstContext, t]);

  const memoryProgressDetail = useMemo(() => {
    if (isFirstContext) {
      const count = flow.syncedCount ?? flow.memoryCount ?? flow.memoryTotalCount;
      if (count != null) {
        return count === 0
          ? t('pluginInstallPanel.firstContextEmpty')
          : t('pluginInstallPanel.firstContextPrepared', { count });
      }
      if (memoryStep?.status === 'running') {
        return t('pluginInstallPanel.firstContextChecking');
      }
      return undefined;
    }

    const processed = flow.memoryProcessedCount;
    const total = flow.memoryTotalCount;
    if (total === 0) {
      return rawRecordsRead
        ? t('pluginInstallPanel.memoryEmptyAfterRaw')
        : t('pluginInstallPanel.memoryEmpty');
    }
    if (processed != null && total != null) {
      const counts = { processed, total, remaining: flow.memoryRemainingCount, failed: flow.memoryFailedCount };
      return flow.memoryFailedCount > 0
        ? t('pluginInstallPanel.memoryProgressWithFailures', counts)
        : t('pluginInstallPanel.memoryProgress', counts);
    }
    if (flow.syncedCount != null && flow.syncedCount > 0) {
      return t('pluginInstallPanel.memoryTotal', { count: flow.syncedCount });
    }
    if (memoryStep?.status === 'running') {
      return t('pluginInstallPanel.memoryChecking');
    }
    return undefined;
  }, [
    flow.memoryProcessedCount,
    flow.memoryFailedCount,
    flow.memoryCount,
    flow.memoryTotalCount,
    flow.syncedCount,
    rawRecordsRead,
    flow.memoryRemainingCount,
    memoryStep?.status,
    isFirstContext,
    t,
  ]);

  const labels: Record<InstallStepId, string> = {
    install: t('pluginInstallPanel.stepInstall'),
    enable: t(isFirstContext ? 'pluginInstallPanel.firstContextConnecting' : 'pluginInstallPanel.stepEnable'),
    sync: t(isFirstContext ? 'pluginInstallPanel.firstContextReading' : 'pluginInstallPanel.stepSync'),
    memory: isFirstContext
      ? flow.syncDeferred
        ? t('pluginInstallPanel.memoryWaitingForSync')
        : memoryHasNoNewRecords
          ? t('pluginInstallPanel.firstContextNoNewTitle')
          : memoryStep?.status === 'done'
            ? t('pluginInstallPanel.firstContextReadyTitle')
            : t('pluginInstallPanel.stepFirstContext')
      : flow.syncDeferred
        ? t('pluginInstallPanel.memoryWaitingForSync')
        : memoryHasNoNewRecords
          ? t('pluginInstallPanel.memoryNoNewTitle')
          : memoryStep?.status === 'error' && flow.memoryFailedCount > 0
            ? t(flow.memoryProcessedCount ? 'pluginInstallPanel.memoryPartiallyFailed' : 'pluginInstallPanel.memoryFailed')
          : flow.memoryReady
            ? t('pluginInstallPanel.readyTitle')
            : flow.backfillNote
              ? t('pluginInstallPanel.memoryReadying')
              : t('pluginInstallPanel.stepMemory'),
  };

  const details: Partial<Record<InstallStepId, string>> = {
    sync: syncProgressDetail,
    memory: memoryProgressDetail,
  };
  const closeLabel =
    flow.phase === 'done' && isSourceMarketplace
      ? t('pluginInstallPanel.viewSource')
      : flow.phase === 'done' && flow.backfillNote && !flow.memoryReady
      ? t('pluginInstallPanel.closeBackground')
      : t('pluginInstallPanel.close');
  const closeDisabled = flow.phase === 'loading' || flow.phase === 'running';
  const needsPluginUpdate = sourceSyncRecovery(flow.syncFailure?.failure)?.action === 'updatePlugin';
  if (!open) {
    return null;
  }

  // Install-mode consent gate: show the declared capabilities and require
  // acceptance before the registry install runs. Already-installed plugins
  // (installMode=false) were consented at install time and skip this.
  if (installMode && (!consented || !matchingPlan)) {
    return (
      <PluginRegistryPlanReview
        key={`${pluginId ?? ''}:${registryRefreshKey}`}
        pluginId={pluginId ?? ''}
        update={false}
        connectionName={isFirstContext ? name : undefined}
        connectionIcon={icon}
        onConfirm={plan => { setApprovedPlan(plan); setConsented(true); }}
        onCancel={closePanel}
      />
    );
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) closePanel();
      }}
    >
      <DialogContent className="flex max-h-[90dvh] max-w-lg flex-col">
        <DialogHeader className="pb-5 pr-14">
          <DialogTitle className="flex items-center gap-2.5">
            {icon ? (
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-muted/55">
                <PluginIcon iconId={icon} className="h-5 w-5" />
              </span>
            ) : null}
            <span>{name}</span>
          </DialogTitle>
          <DialogDescription>
            {isHistoryImport
              ? t('pluginInstallPanel.importerDescription')
              : isFirstContext
              ? scope
                ? t('pluginInstallPanel.firstReadScope', { scope })
                : t('pluginInstallPanel.firstContextDescription')
              : isSourceMarketplace
              ? t('pluginInstallPanel.sourceDescription')
              : flow.description ?? t('pluginInstallPanel.description')}
          </DialogDescription>
        </DialogHeader>

        <div className="min-h-0 overflow-y-auto px-6 pb-5">
          {flow.phase === 'unsupported' ? (
            <p className="text-sm text-muted-foreground">{t('pluginInstallPanel.unsupported')}</p>
          ) : flow.phase === 'awaiting_fields' ? (
            picker && flow.connectionId ? (
              <PluginSettingsCustomBlocks
                connectionId={flow.connectionId}
                blocks={[picker]}
                values={{ ...values, ...(picker.depends_on_key ? { [picker.depends_on_key]: true } : {}) }}
                onChange={handleFieldChange}
              />
            ) :
            isFirstContext && flow.flow ? <FirstContextConnectionFields flow={flow.flow} values={values} onChange={handleFieldChange} /> :
            <PluginSettingsFields
              compact
              fields={fieldSpecs}
              values={values}
              onChange={handleFieldChange}
            />
          ) : flow.phase !== 'error' ? (
            <InstallStepper steps={flow.steps} labels={labels} details={details} compact={isFirstContext} />
          ) : null}

          {flow.phase === 'done' && isHistoryImport ? (
            <p className="mt-3 text-xs text-muted-foreground">
              {t('pluginInstallPanel.importerInstalledDescription')}
            </p>
          ) : flow.phase === 'done' && isFirstContext && !flow.syncDeferred ? (
            <p className="mt-3 text-xs text-muted-foreground">
              {t('pluginInstallPanel.firstContextBackfillHint')}
            </p>
          ) : flow.phase === 'done' && flow.backfillNote ? (
            <p className="mt-3 text-xs text-muted-foreground">
              {flow.syncDeferred
                ? t('pluginInstallPanel.syncBackgroundNote')
                : t('pluginInstallPanel.backfillNote')}
            </p>
          ) : null}
          {flow.phase === 'error' && flow.error ? (
            flow.syncFailure
              ? <SourceSyncIssue
                  key={flow.connectionId}
                  message={flow.error}
                  failure={flow.syncFailure.failure}
                  sourceName={flow.sourceName}
                  firstContext={isFirstContext}
                  onLeave={closePanel}
                  onAuthorize={
                    flow.sourceName && flow.connectionId
                      ? async () => {
                          const sourceName = flow.sourceName;
                          const connectionId = flow.connectionId;
                          if (!sourceName || !connectionId) return;
                          const result = await sourcesApi.requestAuthorization(sourceName, connectionId, values);
                          if (!result.authorized) {
                            throw new Error(result.message || t('app:sourceRecovery.permissionTitle'));
                          }
                          flow.retry();
                        }
                      : undefined
                  }
                />
              : <p role="alert" className="mt-3 wrap-break-word text-xs text-destructive">{flow.error}</p>
          ) : null}
        </div>

        <DialogFooter>
          {flow.phase === 'awaiting_fields' ? (
            <Button
              type="button"
              className="min-w-22"
              disabled={!allRequiredSatisfied}
              onClick={() => flow.submitFields(values)}
            >
              {t('pluginInstallPanel.connect')}
            </Button>
          ) : flow.phase === 'error' ? (
            <>
              <Button type="button" variant="ghost" onClick={closePanel}>{t('app:sourceRecovery.skip')}</Button>
              {!needsPluginUpdate ? (
                <Button type="button" variant="outline" onClick={flow.retry}>
                  {t('pluginInstallPanel.errorRetry')}
                </Button>
              ) : null}
            </>
          ) : (
            <button
              type="button"
              className="min-w-22 rounded-md border border-border px-3 py-1.5 text-center text-xs font-medium transition hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:bg-transparent"
              disabled={closeDisabled}
              onClick={closePanel}
            >
              {closeLabel}
            </button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export default PluginInstallPanel;
