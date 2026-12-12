import { getErrorMessage } from '@/utils/error-handler';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  sourcesApi,
  type MemoryReadinessResponse,
  type SourceStatusItem,
  type SourceSyncActivity,
} from '../api/modules/sources';
import {
  isPluginInstallTimeoutError,
  isPluginRegistryChangedError,
  pluginsApi,
  type ActivationFlowSpec,
  type PluginConnection,
  type PluginSettingsUiBlockSpec,
  type PluginInstallJobSnapshot,
} from '../api/modules/plugins';
import type { PluginInstallPanelContext } from '../stores/pluginInstallPanel';
import { calendarPicker, hasCalendarSelection } from '@/utils/calendar-selection';
import { connectionInput, mergeConnectionSettings } from '@/utils/plugin-connection-settings';
import { firstContextSyncKeys } from '@/utils/first-context-settings';

export type InstallStepId = 'install' | 'enable' | 'sync' | 'memory';
export type StepStatus = 'pending' | 'running' | 'background' | 'done' | 'error' | 'skipped';
export interface InstallStep {
  id: InstallStepId;
  status: StepStatus;
}
export type FlowPhase = 'loading' | 'awaiting_fields' | 'running' | 'done' | 'unsupported' | 'error';

const SYNC_POLL_MS = 1500;
const SYNC_TIMEOUT_MS = 90_000;
const MEMORY_TIMEOUT_MS = 20_000;
const MEMORY_POLL_WAIT_MS = 1_500;
const MEMORY_POLL_PAUSE_MS = 250;
const MEMORY_BACKGROUND_POLL_MS = 3_000;
const FIRST_CONTEXT_MAX_ITEMS_PER_SYNC = 200;

function memoryStepStatus(
  readiness: MemoryReadinessResponse,
  context: PluginInstallPanelContext,
): 'done' | 'error' | 'background' {
  if (context === 'first_context' || readiness.l1_event_count === 0 || readiness.l2_ready) return 'done';
  if (readiness.l2_failed_count > 0 && readiness.l2_remaining_count === 0) return 'error';
  return 'background';
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

const hasOwn = (value: object, key: string): boolean =>
  Object.prototype.hasOwnProperty.call(value, key);

function getFieldDefaults(flow: ActivationFlowSpec): Record<string, unknown> {
  const defaults: Record<string, unknown> = {};
  for (const field of flow.fields ?? []) {
    if (!field.required && hasOwn(field, 'default')) {
      defaults[field.key] = field.default;
    }
  }
  return defaults;
}

function getSourceSettingsPrefix(flow: ActivationFlowSpec): string | null {
  const enabledKey = typeof flow.enabled_key === 'string' ? flow.enabled_key : '';
  if (!enabledKey.startsWith('sources.') || !enabledKey.endsWith('.enabled')) {
    return null;
  }
  return enabledKey.slice(0, -'.enabled'.length);
}

function getFirstContextHostDefaults(flow: ActivationFlowSpec): Record<string, unknown> {
  const prefix = getSourceSettingsPrefix(flow);
  if (!prefix) {
    return {};
  }
  return {
    [`${prefix}.max_items_per_sync`]:
      flow.first_context?.max_items_per_sync ?? FIRST_CONTEXT_MAX_ITEMS_PER_SYNC,
  };
}

function applyFirstContextDefaults(
  flow: ActivationFlowSpec,
  values: Record<string, unknown>,
): Record<string, unknown> {
  const overrides = getFirstContextOverrides(flow);
  const syncChoices = Object.fromEntries(firstContextSyncKeys(flow)
    .filter(key => hasOwn(values, key)).map(key => [key, values[key]]));
  return {
    ...getFieldDefaults(flow),
    ...getFirstContextHostDefaults(flow),
    ...values,
    ...(overrides ?? {}),
    ...syncChoices,
  };
}

function getFirstContextOverrides(flow: ActivationFlowSpec): Record<string, unknown> | null {
  if (!isRecord(flow.first_context)) {
    return null;
  }
  const overrides = flow.first_context.settings_overrides;
  if (!isRecord(overrides)) {
    return null;
  }
  return Object.fromEntries(Object.entries(overrides).filter(([key, value]) => {
    if (!key.endsWith('.initial_sync_policy')) return true;
    const field = flow.fields.find(candidate => candidate.key === key);
    return field?.type === 'select' && field.options.some(option => option.value === value);
  }));
}

function visibleFlowForPanelContext(
  flow: ActivationFlowSpec,
  panelContext: PluginInstallPanelContext,
): ActivationFlowSpec {
  if (panelContext !== 'first_context') {
    return flow;
  }
  const overrides = getFirstContextOverrides(flow);
  const defaultValues = getFieldDefaults(flow);
  const hiddenFieldKeys = new Set([
    ...Object.keys(defaultValues),
    ...Object.keys(overrides ?? {}),
  ]);
  return {
    ...flow,
    fields: (flow.fields ?? [])
      .filter((field) => firstContextSyncKeys(flow).includes(field.key) || !hiddenFieldKeys.has(field.key))
      .map(field => overrides && hasOwn(overrides, field.key) ? { ...field, default: overrides[field.key] } : field),
  };
}

export interface UsePluginInstallFlowResult {
  phase: FlowPhase;
  steps: InstallStep[];
  flow: ActivationFlowSpec | null;
  calendarSelection?: PluginSettingsUiBlockSpec | null;
  sourceName: string | null;
  connectionId: string | null;
  description: string | null;
  installProgress: PluginInstallJobSnapshot | null;
  syncedCount: number | null;
  syncedRawCount: number | null;
  syncDeferred: boolean;
  memoryReady: boolean;
  memoryCount: number | null;
  memoryTotalCount: number | null;
  memoryProcessedCount: number | null;
  memoryRemainingCount: number | null;
  memoryFailedCount: number;
  backfillNote: boolean;
  error: string | null;
  syncFailure: SourceSyncActivity | null;
  submitFields: (values: Record<string, unknown>) => void;
  retry: () => void;
}

const sleep = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * State machine that drives the honest plugin-connect flow for the
 * PluginInstallPanel. Phases:
 *
 *   loading → [awaiting_fields] → running(enable→sync→memory)
 *           → done | unsupported | error
 *
 * Honest signals:
 *   - ① install: real installFromRegistryWithProgress onProgress (install mode only).
 *   - ② enable: collect manifest fields, create an explicit connection, authorize.
 *   - ③ sync: trigger requestSync, then poll /sources/status until the source's
 *     last_success advances beyond the baseline; "soft-done" on timeout (work
 *     continues in the background, the bell surfaces it) + backfillNote.
 *   - ④ memory: short bounded getMemoryReadiness polls. Normal plugin panels
 *     wait for l2_ready; first-context onboarding only needs L1 samples for
 *     the first chat, so it finishes after the readiness count is available.
 *     Each poll refreshes the visible counts.
 *
 * Manual source setup and importers use the installed manifest's field schema.
 */
export function usePluginInstallFlow(
  pluginId: string | null,
  installMode: boolean,
  panelContext: PluginInstallPanelContext = 'default',
  expectedRegistryFingerprint: string | null = null,
  onRegistryChanged?: () => void,
): UsePluginInstallFlowResult {
  const { t } = useTranslation('app');
  const [phase, setPhase] = useState<FlowPhase>('loading');
  const [flow, setFlow] = useState<ActivationFlowSpec | null>(null);
  const [calendarSelection, setCalendarSelection] = useState<PluginSettingsUiBlockSpec | null>(null);
  const [sourceName, setSourceName] = useState<string | null>(null);
  const [connectionId, setConnectionId] = useState<string | null>(null);
  const [description, setDescription] = useState<string | null>(null);
  const [installProgress, setInstallProgress] = useState<PluginInstallJobSnapshot | null>(null);
  const [syncedCount, setSyncedCount] = useState<number | null>(null);
  const [syncedRawCount, setSyncedRawCount] = useState<number | null>(null);
  const [syncDeferred, setSyncDeferred] = useState(false);
  const [readiness, setReadiness] = useState<MemoryReadinessResponse | null>(null);
  const [backfillNote, setBackfillNote] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [syncFailure, setSyncFailure] = useState<SourceSyncActivity | null>(null);
  const [steps, setSteps] = useState<InstallStep[]>([]);
  const flowKey = pluginId
    ? `${pluginId}:${installMode ? 'install' : 'connect'}:${panelContext}:${expectedRegistryFingerprint ?? ''}`
    : null;
  const [stateKey, setStateKey] = useState<string | null>(null);
  const startedRef = useRef(false);
  const runTokenRef = useRef(0);
  const installCompletedRef = useRef(false);
  const connectionIdRef = useRef<string | null>(null);
  const connectionValuesRef = useRef<Record<string, unknown>>({});
  const retryableRef = useRef(false);
  const fieldsResolveRef = useRef<((v: Record<string, unknown>) => void) | null>(null);

  const resetTransientState = useCallback(() => {
    setSyncFailure(null);
    setPhase('loading');
    setFlow(null);
    setCalendarSelection(null);
    setSourceName(null);
    setConnectionId(null);
    setDescription(null);
    setInstallProgress(null);
    setSyncedCount(null);
    setSyncedRawCount(null);
    setSyncDeferred(false);
    setReadiness(null);
    setBackfillNote(false);
    setError(null);
    setSteps([]);
  }, []);

  const setStep = useCallback((id: InstallStepId, status: StepStatus) => {
    setSteps((prev) => prev.map((s) => (s.id === id ? { ...s, status } : s)));
  }, []);

  const findSource = useCallback(
    async (connectionId: string, sourceName?: string): Promise<SourceStatusItem | undefined> => {
      const status = await sourcesApi.getStatus();
      return status.sources.find((s) => s.plugin_id === pluginId && s.connection_id === connectionId
        && (sourceName === undefined || s.source_name === sourceName));
    },
    [pluginId],
  );

  useEffect(() => {
    runTokenRef.current += 1;
    installCompletedRef.current = false;
    connectionIdRef.current = null;
    connectionValuesRef.current = {};
    retryableRef.current = false;
    fieldsResolveRef.current = null;
    startedRef.current = false;
    setStateKey(flowKey);
    resetTransientState();
    return () => {
      runTokenRef.current += 1;
      retryableRef.current = false;
      fieldsResolveRef.current?.({});
      fieldsResolveRef.current = null;
    };
  }, [flowKey, resetTransientState]);

  const run = useCallback(async (runToken: number) => {
    if (!pluginId || (installMode && !expectedRegistryFingerprint)) return;
    const isActive = () => runTokenRef.current === runToken;
    retryableRef.current = false;
    setError(null);
    setFlow(null);
    setSourceName(null);
    setDescription(null);
    const initialSteps: InstallStep[] = [
      ...(installMode
        ? [{
            id: 'install' as const,
            status: installCompletedRef.current ? 'done' as const : 'pending' as const,
          }]
        : []),
      ...(panelContext === 'history_import'
        ? [{ id: 'enable' as const, status: 'pending' as const }]
        : [
            { id: 'enable' as const, status: 'pending' as const },
            { id: 'sync' as const, status: 'pending' as const },
            { id: 'memory' as const, status: 'pending' as const },
          ]),
    ];
    setSteps(initialSteps);
    setPhase('loading');
    setInstallProgress(null);
    setSyncedCount(null);
    setSyncedRawCount(null);
    setSyncDeferred(false);
    setReadiness(null);
    setBackfillNote(false);

    try {
      // ① install (registry only)
      if (installMode && !installCompletedRef.current) {
        const confirmedFingerprint = expectedRegistryFingerprint;
        if (!confirmedFingerprint) return;
        setStep('install', 'running');
        await pluginsApi.installFromRegistryWithProgress(
          pluginId,
          confirmedFingerprint,
          (snap) => {
            if (isActive()) setInstallProgress(snap);
          },
        );
        if (!isActive()) return;
        installCompletedRef.current = true;
        setStep('install', 'done');
      }

      const installed = (await pluginsApi.list()).plugins.find((item) => item.manifest.plugin_id === pluginId);
      if (!installed) throw new Error('Installed plugin is unavailable');
      if (!isActive()) return;

      const manifest = installed.manifest;
      const manualSource = panelContext === 'manual_source'
        || (panelContext === 'source_marketplace' && !manifest.activation_flow && manifest.contribution_types.includes('source'));
      const activationFlow = manifest.activation_flow ?? (manualSource || panelContext === 'history_import' ? {
        title: manifest.name, description: manifest.description,
        confirm_label: t('pluginInstallPanel.connect'), cancel_label: t('pluginInstallPanel.close'),
        enabled_key: '', configured_key: '', fields: manifest.settings_fields,
      } : null);
      if (!activationFlow) {
        setPhase('unsupported');
        return;
      }
      // The manifest schema owns field types/defaults, including required fields
      // omitted from the onboarding presentation metadata.
      const picker = calendarPicker(manifest.settings_ui_blocks);
      const fieldKeys = new Set(activationFlow.fields.map((field) => field.key));
      if (panelContext === 'first_context') {
        firstContextSyncKeys(activationFlow).forEach(key => fieldKeys.add(key));
      }
      const canonicalFlow = {
        ...activationFlow,
        fields: manifest.settings_fields.filter((field) =>
          field.key !== activationFlow.enabled_key && field.key !== activationFlow.configured_key
          && field.key !== picker?.value_key
          && ((manualSource && !manifest.activation_flow) || fieldKeys.has(field.key) || field.required)),
      };
      const visibleFlow = visibleFlowForPanelContext(canonicalFlow, panelContext);
      setFlow(visibleFlow);
      setDescription(installed.manifest.description);

      // fields gate
      let values: Record<string, unknown> = connectionValuesRef.current;
      if (!connectionIdRef.current && (visibleFlow.fields.length > 0 || manualSource || panelContext === 'first_context')) {
        setPhase('awaiting_fields');
        values = await new Promise<Record<string, unknown>>((resolve) => {
          fieldsResolveRef.current = resolve;
        });
        if (!isActive()) return;
      }
      if (panelContext === 'first_context') {
        values = applyFirstContextDefaults(canonicalFlow, values);
      }
      setPhase('running');

      // ② create once; retries resume the same connection without replaying
      // stale settings or credential writes over changes made during setup.
      setStep('enable', 'running');
      let activeConnectionId = connectionIdRef.current;
      const checkConnection = (connection: PluginConnection, expectedId?: string) => {
        if (connection.plugin_id !== pluginId || !connection.connection_id
          || (expectedId && connection.connection_id !== expectedId)) {
          throw new Error('Connection response identity mismatch');
        }
      };
      if (!activeConnectionId) {
        const input = connectionInput(manifest.settings_fields, {
          ...values,
          ...(activationFlow.enabled_key ? { [activationFlow.enabled_key]: !picker } : {}),
          ...(activationFlow.configured_key ? { [activationFlow.configured_key]: !picker } : {}),
          ...(picker ? { [picker.value_key]: [] } : {}),
        });
        const connection = await pluginsApi.createConnection(pluginId, {
          display_name: manifest.name, enabled: true, ...input,
        });
        if (!isActive()) return;
        checkConnection(connection);
        activeConnectionId = connection.connection_id;
        connectionIdRef.current = activeConnectionId;
        connectionValuesRef.current = values;
      } else {
        const connection = await pluginsApi.getConnection(pluginId, activeConnectionId);
        if (!isActive()) return;
        checkConnection(connection, activeConnectionId);
        if (!connection.enabled) {
          const updated = await pluginsApi.updateConnection(pluginId, activeConnectionId, {
            expected_revision: connection.revision, enabled: true,
          });
          if (!isActive()) return;
          checkConnection(updated, activeConnectionId);
        }
      }
      if (!isActive()) return;
      setConnectionId(activeConnectionId);
      if (panelContext === 'history_import') {
        setStep('enable', 'done');
        setPhase('done');
        return;
      }
      let src = await findSource(activeConnectionId);
      if (!isActive()) return;
      if (!src) throw new Error('Connection source is unavailable');
      setSourceName(src.source_name);
      if (activationFlow.authorize_on_confirm) {
        const auth = await sourcesApi.requestAuthorization(
          src.source_name,
          src.connection_id,
          values,
        );
        if (!isActive()) return;
        if (!auth.authorized) throw new Error(auth.message || 'authorization_denied');
      }
      if (!isActive()) return;
      if (picker) {
        // The OS grant permits discovery. The user still owns the selection.
        const connection = await pluginsApi.getConnection(pluginId, activeConnectionId);
        if (!isActive()) return;
        checkConnection(connection, activeConnectionId);
        setCalendarSelection(picker);
        setPhase('awaiting_fields');
        const selection = await new Promise<Record<string, unknown>>((resolve) => {
          fieldsResolveRef.current = resolve;
        });
        if (!isActive()) return;
        setCalendarSelection(null);
        setPhase('running');
        const ids = selection[picker.value_key];
        if (!hasCalendarSelection(ids) || !activationFlow.enabled_key || !activationFlow.configured_key) {
          throw new Error(t('app:settings.timeline.activation.calendarSelectionRequired'));
        }
        const updated = await pluginsApi.updateConnection(pluginId, activeConnectionId, {
          expected_revision: connection.revision,
          settings: mergeConnectionSettings(connection.settings, {
            [picker.value_key]: ids,
            [activationFlow.enabled_key]: true,
            [activationFlow.configured_key]: true,
          }),
        });
        if (!isActive()) return;
        checkConnection(updated, activeConnectionId);
        src = await findSource(activeConnectionId);
        if (!isActive()) return;
        if (!src?.enabled) throw new Error(t('app:plugins.connections.saveFailed'));
      }
      setStep('enable', 'done');

      if ((manualSource || panelContext === 'source_marketplace') && (src.supports_pull_sync === false || src.enabled === false)) {
        setStep('sync', 'skipped');
        setStep('memory', 'skipped');
        setPhase('done');
        return;
      }

      // Follow the new job, ignoring a terminal failure from before this request.
      setStep('sync', 'running');
      setSyncFailure(null);
      const baseSuccess = src.last_success ?? null;
      const baseJob = src.sync_activity;
      const followsExistingJob = baseJob && ['queued', 'running', 'retrying', 'continuing'].includes(baseJob.status);
      const sync = await sourcesApi.requestSync(
        src.source_name,
        src.connection_id,
        panelContext === 'first_context' ? { firstContext: true } : undefined,
      );
      if (!isActive()) return;
      if (sync.connection_id !== src.connection_id || sync.source_name !== src.source_name) {
        throw new Error('Sync response identity mismatch');
      }
      const deadline = Date.now() + SYNC_TIMEOUT_MS;
      let synced = false;
      while (Date.now() < deadline) {
        await sleep(SYNC_POLL_MS);
        if (!isActive()) return;
        const cur = await findSource(src.connection_id, src.source_name);
        if (!isActive()) return;
        const activity = cur?.sync_activity;
        if (activity?.status === 'failed' && (followsExistingJob || activity.job_id !== baseJob?.job_id)) {
          setSyncFailure(activity);
          throw new Error(activity.error || cur?.last_error || t('sourceRecovery.failed'));
        }
        if (cur && cur.last_success && cur.last_success !== baseSuccess) {
          setSyncedCount(typeof cur.last_result_count === 'number' ? cur.last_result_count : null);
          setSyncedRawCount(
            typeof cur.last_raw_result_count === 'number' ? cur.last_raw_result_count : null,
          );
          synced = true;
          break;
        }
      }
      // soft-done on timeout: background sync continues and the bell notifies.
      setStep('sync', 'done');
      if (!synced) {
        setSyncDeferred(true);
        setBackfillNote(true);
        setStep('memory', 'skipped');
        setPhase('done');
        return;
      }

      // ④ build memory (short polling — backend flushes + reports the source backlog)
      setStep('memory', 'running');
      const memoryDeadline = Date.now() + MEMORY_TIMEOUT_MS;
      const isFirstContext = panelContext === 'first_context';
      let status: 'done' | 'error' | 'background';
      while (true) {
        const remainingWait = Math.max(0, memoryDeadline - Date.now());
        const readiness = await sourcesApi.getMemoryReadiness(src.source_name, src.connection_id, {
          maxWaitMs: isFirstContext ? 0 : Math.min(MEMORY_POLL_WAIT_MS, remainingWait),
        });
        if (!isActive()) return;
        if (readiness.connection_id !== src.connection_id || readiness.source_name !== src.source_name) {
          throw new Error('Memory readiness response identity mismatch');
        }
        setReadiness(readiness);
        status = memoryStepStatus(readiness, panelContext);
        if (status !== 'background' || Date.now() >= memoryDeadline) break;
        await sleep(MEMORY_POLL_PAUSE_MS);
        if (!isActive()) return;
      }
      setBackfillNote(status === 'background');
      setStep('memory', status);
      setPhase('done');
      while (status === 'background' && isActive()) {
        await sleep(MEMORY_BACKGROUND_POLL_MS);
        if (!isActive()) return;
        try {
          const readiness = await sourcesApi.getMemoryReadiness(src.source_name, src.connection_id, {
            maxWaitMs: MEMORY_POLL_WAIT_MS,
          });
          if (!isActive()) return;
          if (readiness.connection_id !== src.connection_id || readiness.source_name !== src.source_name) return;
          setReadiness(readiness);
          status = memoryStepStatus(readiness, panelContext);
          if (status !== 'background') {
            setBackfillNote(false);
            setStep('memory', status);
            return;
          }
        } catch {
          // Keep the completed connect flow usable; the background worker and
          // notification surfaces can still report final readiness.
          return;
        }
      }
    } catch (e) {
      if (!isActive()) return;
      if (isPluginRegistryChangedError(e)) {
        resetTransientState();
        onRegistryChanged?.();
        return;
      }
      setError(
        isPluginInstallTimeoutError(e)
          ? t('settings.marketplace.feedback.installTimedOut')
          : getErrorMessage(e) || String(e),
      );
      setSteps((prev) => prev.map((s) => (s.status === 'running' ? { ...s, status: 'error' } : s)));
      retryableRef.current = true;
      setPhase('error');
    }
  }, [
    pluginId,
    installMode,
    panelContext,
    expectedRegistryFingerprint,
    onRegistryChanged,
    t,
    resetTransientState,
    setStep,
    findSource,
  ]);

  useEffect(() => {
    if (
      !pluginId
      || (installMode && !expectedRegistryFingerprint)
      || !flowKey
      || stateKey !== flowKey
      || startedRef.current
    ) return;
    startedRef.current = true;
    void run(runTokenRef.current);
  }, [
    pluginId,
    installMode,
    expectedRegistryFingerprint,
    flowKey,
    stateKey,
    run,
  ]);

  const renderedRunToken = runTokenRef.current;
  const submitFields = useCallback((values: Record<string, unknown>) => {
    if (runTokenRef.current !== renderedRunToken) return;
    if (calendarSelection && !hasCalendarSelection(values[calendarSelection.value_key])) return;
    fieldsResolveRef.current?.(values);
    fieldsResolveRef.current = null;
  }, [calendarSelection, renderedRunToken]);

  const retry = useCallback(() => {
    if (!retryableRef.current || runTokenRef.current !== renderedRunToken) return;
    retryableRef.current = false;
    setInstallProgress(null);
    setSyncedCount(null);
    setSyncedRawCount(null);
    setSyncDeferred(false);
    setReadiness(null);
    setBackfillNote(false);
    startedRef.current = true;
    runTokenRef.current += 1;
    void run(runTokenRef.current);
  }, [run, renderedRunToken]);

  const stateMatchesRequest = stateKey === flowKey;

  return {
    phase: stateMatchesRequest ? phase : 'loading',
    calendarSelection: stateMatchesRequest ? calendarSelection : null,
    steps: stateMatchesRequest ? steps : [],
    flow: stateMatchesRequest ? flow : null,
    sourceName: stateMatchesRequest ? sourceName : null,
    connectionId: stateMatchesRequest ? connectionId : null,
    description: stateMatchesRequest ? description : null,
    installProgress: stateMatchesRequest ? installProgress : null,
    syncedCount: stateMatchesRequest ? syncedCount : null,
    syncedRawCount: stateMatchesRequest ? syncedRawCount : null,
    syncDeferred: stateMatchesRequest ? syncDeferred : false,
    memoryReady: stateMatchesRequest && readiness?.l2_ready === true,
    memoryCount: stateMatchesRequest ? readiness?.l1_event_count ?? null : null,
    memoryTotalCount: stateMatchesRequest ? readiness?.l2_total_count ?? null : null,
    memoryProcessedCount: stateMatchesRequest ? readiness?.l2_processed_count ?? null : null,
    memoryRemainingCount: stateMatchesRequest ? readiness?.l2_remaining_count ?? null : null,
    memoryFailedCount: stateMatchesRequest ? readiness?.l2_failed_count ?? 0 : 0,
    backfillNote: stateMatchesRequest ? backfillNote : false,
    error: stateMatchesRequest ? error : null,
    syncFailure: stateMatchesRequest ? syncFailure : null,
    submitFields,
    retry,
  };
}
