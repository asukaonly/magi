import { useEffect, useRef, useState } from 'react';
import { History, RefreshCw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';

import { pluginsApi, type ActivationFlowSpec } from '@/api/modules/plugins';
import { sourcesApi, type SourceStatusItem } from '@/api/modules/sources';
import { PluginActivationDialog } from '@/components/plugins/PluginActivationDialog';
import { useConnectionSettingsContext } from '@/components/settings/ConnectionSettingsContext';
import {
  SourceBackfillDialog,
  type SourceBackfillSelection,
} from '@/components/sources/SourceBackfillDialog';
import PluginSettingsCustomBlocks from '@/components/settings/PluginSettingsCustomBlocks';
import PluginSettingsActions from '@/components/settings/PluginSettingsActions';
import PluginSettingsFields from '@/components/settings/PluginSettingsFields';
import PluginSettingsTabs, {
  getActiveSettingsTab,
  isTabsSettingsLayout,
} from '@/components/settings/PluginSettingsTabs';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Switch } from '@/components/ui/switch';
import { cn } from '@/lib/utils';
import { sourceSettingsSeed } from '@/hooks/useConnectionSettings';
import { useSourceSync } from '@/hooks/useSourceSync';
import { getErrorMessage } from '@/utils/error-handler';
import { sourceSyncRecovery } from '@/utils/source-sync-recovery';
import { calendarPicker, calendarSelectionUpdates, hasCalendarSelection } from '@/utils/calendar-selection';
import { mergeConnectionSettings } from '@/utils/plugin-connection-settings';
import { getTimelineSourceDescription, getTimelineSourceDisplayName } from '@/utils/timeline-source-copy';

type SourceConnectionEditorProps = {
  source: SourceStatusItem;
  onRefreshSources: () => Promise<void>;
};

const SOURCE_ENABLED_SUFFIX = '.enabled';

const getSourceEnabledKey = (source: SourceStatusItem) =>
  source.fields.find((field) => field.key.endsWith(SOURCE_ENABLED_SUFFIX))?.key ??
  `sources.${source.source_name}.enabled`;

const buildActivationResetValues = (flow: ActivationFlowSpec) =>
  Object.fromEntries(flow.fields.map((field) => [field.key, field.default]));

const formatTimestamp = (value: number | string | null | undefined) => {
  if (value == null || value === '') {
    return null;
  }
  const normalized = typeof value === 'number' ? value * 1000 : Date.parse(value);
  if (!Number.isFinite(normalized)) {
    return String(value);
  }
  return new Intl.DateTimeFormat(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(new Date(normalized));
};

export function SourceConnectionEditor({ source: initialSource, onRefreshSources }: SourceConnectionEditorProps) {
  const { t } = useTranslation('app');
  const sync = useSourceSync(initialSource, { onComplete: onRefreshSources });
  const source = sync.source ?? initialSource;
  const connectionSettings = useConnectionSettingsContext();
  const seed = sourceSettingsSeed(source);
  const draft = connectionSettings.read(seed);
  const patchFields = (updates: Record<string, unknown>) => connectionSettings.patch(seed, updates);
  const picker = calendarPicker(source.settings_ui_blocks);
  const patchField = (key: string, value: unknown) =>
    patchFields(calendarSelectionUpdates(picker, key, value));
  const [savingConnection, setSavingConnection] = useState(false);
  const actionGenerationRef = useRef(0);
  const settingsPendingRef = useRef(false);
  const saveSourceSettings = async (source: SourceStatusItem, updates: Record<string, unknown>): Promise<boolean> => {
    if (settingsPendingRef.current || connectionSettings.read(sourceSettingsSeed(source)).dirty) return false;
    const generation = actionGenerationRef.current;
    const isCurrent = () => generation === actionGenerationRef.current;
    settingsPendingRef.current = true;
    setSavingConnection(true);
    try {
      const connection = await pluginsApi.getConnection(source.plugin_id, source.connection_id);
      if (!isCurrent()) return false;
      if (connection.plugin_id !== source.plugin_id || connection.connection_id !== source.connection_id) throw new Error('Connection response identity mismatch');
      if (connection.revision !== source.connection_revision) throw Object.assign(new Error('Connection revision conflict'), { status: 409 });
      const settings = { ...updates };
      const credentials: Record<string, string> = {};
      const fields = sourceSettingsSeed(source).fields;
      for (const field of fields) {
        if (field.type !== 'secret' || !(field.key in settings)) continue;
        const value = settings[field.key];
        if (typeof value === 'string' && value) credentials[field.key] = value;
        delete settings[field.key];
      }
      await pluginsApi.updateConnection(source.plugin_id, source.connection_id, {
        expected_revision: connection.revision, settings: mergeConnectionSettings(connection.settings, settings), credentials,
      });
      await onRefreshSources();
      return isCurrent();
    } catch (error) {
      if (isCurrent()) {
        const conflict = error != null && typeof error === 'object' && 'status' in error && error.status === 409;
        toast.error(t(conflict ? 'plugins.connections.conflict' : 'plugins.connections.saveFailed'));
      }
      return false;
    } finally {
      if (isCurrent()) { settingsPendingRef.current = false; setSavingConnection(false); }
    }
  };

  const [backfillOpen, setBackfillOpen] = useState(false);
  const [flushing, setFlushing] = useState(false);
  const [activationDialog, setActivationDialog] = useState<{
    source: SourceStatusItem;
    flow: ActivationFlowSpec;
    values: Record<string, unknown>;
  } | null>(null);

  useEffect(() => () => { actionGenerationRef.current += 1; }, []);

  const resolveValue = (key: string, fallback?: unknown) =>
    draft.values[key] ?? source.current_settings[key] ?? fallback;
  const getSourceDisplayName = (source: SourceStatusItem) => getTimelineSourceDisplayName(t, source);

  const handleSourceEnabledChange = (checked: boolean) => {
    const enabledKey = getSourceEnabledKey(source);
    if (!checked) {
      patchFields({ [enabledKey]: false });
      return;
    }
    const flow = source.activation_flow ?? null;
    const activationConfigured = Boolean(
      flow && resolveValue(flow.configured_key, false)
    );
    if (flow && !activationConfigured) {
      setActivationDialog({
        source,
        flow,
        values: Object.fromEntries(flow.fields.map(field => [field.key, resolveValue(field.key, field.default)])),
      });
      return;
    }
    patchFields({ [enabledKey]: true });
  };

  const confirmActivationFlow = async (values: Record<string, unknown>) => {
    if (!activationDialog) {
      return;
    }
    const { source, flow } = activationDialog;
    const generation = actionGenerationRef.current;
    const isCurrent = () => actionGenerationRef.current === generation;
    if (flow.authorize_on_confirm) {
      try {
        const result = await sourcesApi.requestAuthorization(source.source_name, source.connection_id, values);
        if (!isCurrent()) return;
        if (!result.authorized) {
          toast.error(
            t('settings.timeline.errors.authorizationFailed', {
              message: result.message || 'authorization_denied',
            })
          );
          return;
        }
      } catch (error) {
        if (!isCurrent()) return;
        toast.error(t('settings.timeline.errors.authorizationFailed', { message: getErrorMessage(error) || 'unknown' }));
        return;
      }
    }
    const calendar = calendarPicker(source.settings_ui_blocks);
    const saved = await saveSourceSettings(source, {
      ...values,
      [flow.enabled_key]: !calendar,
      [flow.configured_key]: true,
      ...(calendar ? { [calendar.value_key]: [] } : {}),
    });
    if (!saved || !isCurrent()) return;
    toast.success(calendar
      ? t('settings.timeline.activation.calendarSelectionRequired')
      : t('settings.timeline.activation.enabled', { source: getSourceDisplayName(source) }));
    setActivationDialog(null);
  };

  const performSync = async () => {
    const generation = actionGenerationRef.current;
    const isCurrent = () => actionGenerationRef.current === generation;
    try {
      if (!await sync.request()) return;
      if (!isCurrent()) return;
      toast.success(t('settings.timeline.syncQueued', { source: getSourceDisplayName(source) }));
      await onRefreshSources();
    } catch (error) {
      if (!isCurrent()) return;
      toast.error(t('settings.timeline.errors.syncFailed', { message: getErrorMessage(error) || 'unknown' }));
    }
  };

  const performBackfill = async (selection: SourceBackfillSelection) => {
    const generation = actionGenerationRef.current;
    const isCurrent = () => actionGenerationRef.current === generation;
    try {
      if (!await sync.request({
        mode: 'backfill',
        backfillScope: selection.scope,
        backfillStartDate: selection.startDate,
        backfillEndDate: selection.endDate,
      })) return;
      if (!isCurrent()) return;
      toast.success(t('settings.timeline.backfillQueued', { source: getSourceDisplayName(source) }));
      setBackfillOpen(false);
      await onRefreshSources();
    } catch (error) {
      if (!isCurrent()) return;
      toast.error(t('settings.timeline.errors.backfillFailed', { message: getErrorMessage(error) || 'unknown' }));
    }
  };

  const performStateFlush = async () => {
    const generation = actionGenerationRef.current;
    const isCurrent = () => actionGenerationRef.current === generation;
    setFlushing(true);
    try {
      await sourcesApi.requestStateFlush(source.source_name, source.connection_id);
      if (!isCurrent()) return;
      toast.success(t('settings.timeline.stateFlushQueued', { source: getSourceDisplayName(source) }));
      await onRefreshSources();
    } catch (error) {
      if (!isCurrent()) return;
      toast.error(t('settings.timeline.errors.stateFlushFailed', { message: getErrorMessage(error) || 'unknown' }));
    } finally {
      if (isCurrent()) setFlushing(false);
    }
  };

  const getSyncActivityValue = (activationRequired: boolean) => {
    if (source.status === 'retrying' || source.sync_activity?.status === 'retrying') {
      return t('settings.timeline.statuses.retrying', {
        count: source.sync_activity?.attempt_count || 0,
      });
    }
    if (sync.busy === 'latest' || source.running) {
      return t('settings.timeline.statuses.syncing');
    }
    if (sync.pending) {
      return t('settings.timeline.statuses.queued');
    }
    if (activationRequired) {
      return t('settings.timeline.statuses.awaitingSetup');
    }
    if (source.last_error) {
      return t('settings.timeline.statuses.attention');
    }
    return t(source.enabled ? 'settings.timeline.statuses.healthy' : 'settings.timeline.statuses.disabled');
  };

  const handleResetActivation = () => {
    const flow = source.activation_flow ?? null;
    if (!flow) {
      return;
    }
    patchFields({
      ...buildActivationResetValues(flow),
      ...(picker ? { [picker.value_key]: [] } : {}),
      [flow.enabled_key]: false,
      [flow.configured_key]: false,
    });
  };
  const sourceEnabledKey = getSourceEnabledKey(source);
  const sourceEnabled = Boolean(resolveValue(sourceEnabledKey, source.enabled));
  const activationFlow = source.activation_flow ?? null;
  const activationConfigured = Boolean(
    activationFlow && resolveValue(activationFlow.configured_key, false)
  );
  const activationRequired = Boolean(activationFlow && !activationConfigured);
  const selectionRequired = Boolean(picker && !activationRequired
    && !hasCalendarSelection(resolveValue(picker.value_key)));
  const operationallyEnabled = (
    source.enabled
    && sourceEnabled
    && !activationRequired && !selectionRequired
    && source.available !== false
  );
  const retrying = source.status === 'retrying'
    || source.sync_activity?.status === 'retrying';
  const retryAt = retrying
    ? source.sync_activity?.next_attempt_at
    : null;
  const nextRunValue = retryAt
    ? formatTimestamp(retryAt) || '—'
    : source.sync_mode === 'manual'
      ? t('settings.timeline.workspace.manualTrigger')
      : formatTimestamp(source.next_run_at) || '—';
  const detailFields = source.fields.filter(field =>
    field.key !== sourceEnabledKey && field.section !== 'advanced' && field.section !== 'activation'
  );
  const detailValues = {
    ...source.current_settings,
    ...draft.values,
    ...Object.fromEntries(
      detailFields.map((field) => [field.key, resolveValue(field.key, field.default)])
    ),
  };
  const settingsLayout = isTabsSettingsLayout(source.settings_layout)
    ? source.settings_layout
    : null;
  const activeSettingsTab = getActiveSettingsTab(settingsLayout, detailValues);
  const activeSettingsTabUnavailable = activeSettingsTab?.available === false || source.available === false;
  const visibleDetailFields = settingsLayout
    ? detailFields.filter((field) => field.key !== settingsLayout.controller_key)
    : detailFields;
  const showPullSupportHint = !source.supports_pull_sync
    || Boolean(source.last_error && !retrying);
  const errorHint = sourceSyncRecovery(source.sync_activity?.failure)?.action === 'updatePlugin'
    ? t('sourceRecovery.updatePluginHelp')
    : source.last_error;

  const capabilityDisplayName = source.capability_display_name_translated
    || source.capability_display_name || getTimelineSourceDisplayName(t, source);
  const entryDescription = source.entry_description_translated
    || source.entry_description || getTimelineSourceDescription(t, source);
  const needsAttention = (source.last_error && !retrying) || source.status === 'error' || source.available === false;
  const unavailableReason = source.available === false
    ? (source.unavailable_reason_translated || source.unavailable_reason)
    : null;
  const sourceHeaderActions = (
    <div
      className="flex flex-wrap items-center justify-end gap-3"
      data-testid="timeline-source-header-actions"
    >
      {activationFlow && activationConfigured ? (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          disabled={connectionSettings.saving}
          onClick={handleResetActivation}
        >
          {t('settings.timeline.actions.resetActivation')}
        </Button>
      ) : null}
      {operationallyEnabled ? (
        <>
          {source.supports_state_flush ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void performStateFlush()}
              disabled={draft.dirty || flushing}
            >
              <RefreshCw
                className={cn('mr-2 h-4 w-4', flushing && 'animate-spin')}
              />
              {t('settings.timeline.actions.flushStateNow')}
            </Button>
          ) : null}
          <Button
            type="button"
            size="sm"
            onClick={() => void performSync()}
            disabled={
              draft.dirty || !source.supports_pull_sync
              || Boolean(sync.busy)
              || source.running
              || retrying
            }
          >
            <RefreshCw
              className={cn('mr-2 h-4 w-4', sync.busy === 'latest' && 'animate-spin')}
            />
            {t('settings.timeline.actions.syncNow')}
          </Button>
          {source.backfill_scopes?.length && source.supports_pull_sync ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setBackfillOpen(true)}
              disabled={
                draft.dirty || !source.supports_pull_sync
                || Boolean(sync.busy)
                || source.running
                || retrying
              }
            >
              <History
                className={cn('mr-2 h-4 w-4', sync.busy === 'backfill' && 'animate-spin')}
              />
              {t('settings.timeline.actions.backfill')}
            </Button>
          ) : null}
        </>
      ) : null}
      <label className="inline-flex items-center gap-3 text-sm text-foreground">
        <span>{t('settings.timeline.fields.enabled')}</span>
        <Switch
          checked={sourceEnabled && !activationRequired && !selectionRequired}
          onCheckedChange={handleSourceEnabledChange}
          aria-label={t('settings.timeline.fields.enabled')}
          disabled={selectionRequired || source.available === false || savingConnection || connectionSettings.saving || (activationRequired && draft.dirty)}
        />
      </label>
    </div>
  );

  return (
    <div className="w-full space-y-6">
      <header className="border-b border-[hsl(var(--settings-subnav-border)/0.6)] pb-5">
        <div className="flex flex-wrap items-start justify-between gap-5">
          <div className="min-w-0 space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-xl font-semibold tracking-tight text-foreground">{capabilityDisplayName}</h2>
              {needsAttention ? (
                <Badge variant="destructive" className="rounded-md">{t('settings.timeline.statuses.attention')}</Badge>
              ) : null}
            </div>
            <p className="max-w-3xl text-sm leading-6 text-muted-foreground">{entryDescription}</p>
          </div>
          {sourceHeaderActions}
        </div>
      </header>

      <div className="space-y-3 text-sm">
        <div className="flex flex-wrap gap-x-6 gap-y-2 text-muted-foreground" role="status">
          <span className="font-medium text-foreground">{getSyncActivityValue(activationRequired || selectionRequired)}</span>
          <span>{t('settings.timeline.workspace.lastRun')}: <span>{formatTimestamp(source.last_run_at) || '—'}</span></span>
          <span>{t('settings.timeline.workspace.nextRun')}: <span>{nextRunValue}</span></span>
        </div>
        {selectionRequired ? <p className="text-sm">{t('settings.timeline.activation.calendarSelectionRequired')}</p> : null}
        {draft.dirty ? <p className="text-xs text-muted-foreground">{t('plugins.connections.saveBeforeAction')}</p> : null}
        {showPullSupportHint || unavailableReason ? <p role="alert" className="text-destructive">
          {unavailableReason || errorHint || t('settings.timeline.workspace.pushOnly')}
        </p> : null}
      </div>

      <PluginSettingsTabs layout={settingsLayout} values={detailValues} onChange={patchField}>
        {!activeSettingsTabUnavailable ? (
          <>
            <PluginSettingsCustomBlocks
              key={`blocks-${activeSettingsTab?.value}`}
              connectionId={source.connection_id}
              blocks={source.settings_ui_blocks ?? []}
              values={detailValues}
              onChange={patchField}
            />
            <PluginSettingsFields
              activeTab={activeSettingsTab?.value}
              fields={visibleDetailFields}
              values={detailValues}
              onChange={patchField}
              pluginId={source.plugin_id}
            />
            {draft.error ? <div role="alert" className="space-y-2 text-sm text-destructive">
              <p>{t(`plugins.connections.${draft.error}`)}</p>
              <Button variant="outline" disabled={connectionSettings.saving} onClick={() => {
                connectionSettings.discard(seed);
                void onRefreshSources();
              }}>{t('plugins.connections.reloadEditor')}</Button>
            </div> : null}
            <PluginSettingsActions
              key={`actions-${activeSettingsTab?.value}`}
              pluginId={source.plugin_id}
              connectionId={source.connection_id}
              connectionEnabled={source.enabled}
              disabled={draft.dirty || connectionSettings.saving}
              actions={source.settings_actions ?? []}
              values={detailValues}
              onSettingsUpdates={(connectionId, updates) => {
                if (connectionId === source.connection_id) patchFields(updates);
              }}
              onActionSettled={onRefreshSources}
            />
          </>
        ) : null}
      </PluginSettingsTabs>

      {activationDialog ? (
        <PluginActivationDialog
          open
          onClose={() => setActivationDialog(null)}
          flow={activationDialog.flow}
          initialValues={activationDialog.values}
          onConfirm={confirmActivationFlow}
          pluginId={activationDialog.source.plugin_id}
        />
      ) : null}
      <SourceBackfillDialog
        open={backfillOpen && operationallyEnabled && !draft.dirty}
        timeZone={source.backfill_timezone}
        scopes={source.backfill_scopes ?? []}
        sourceLabel={`${getSourceDisplayName(source)} · ${source.connection_display_name}`}
        isSubmitting={sync.submitting === 'backfill'}
        onOpenChange={setBackfillOpen}
        onConfirm={performBackfill}
      />
    </div>
  );
}
