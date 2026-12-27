import { fetchSharedSystemConfig } from '@/runtime/config-read-cache';
import { CenterMaintenanceBoundary } from '@/components/connections/CenterMaintenanceBoundary';
import { readDevicePreferences } from '@/runtime/device-preferences';
import { APP_EVENTS } from '@/constants/events';
import { setCenterStorageScope } from '@/runtime/center-storage';
import { recoverPendingCenterMaintenance } from '@/hooks/clearAllMemory';
import { ConnectionOnboarding } from '@/components/onboarding/ConnectionOnboarding';
import { SampleSetupScope } from '@/components/onboarding/SampleSetup';
import { connectionErrorKey } from '@/components/connections/connectionErrors';
import { listConnectionProfiles, selectConnectionProfile, type ConnectionProfile } from '@/runtime/connections';
import { FirstConnectionHandoff } from './firstConnectionHandoff';
import { invalidateOfflineConnection, confirmOfflineConnection, openOfflineConnection, readOfflineConnection, type OfflineConnection } from '@/runtime/offline-connection';
import { OfflineChatView } from './OfflineChatView';
import { ClientResetAction } from './ClientResetAction';
/**
 * Application entry point.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Copy, RotateCw } from 'lucide-react';
import { toast } from 'sonner';
import App from '@/App';
import i18n from '@/i18n';
import { configureApiClient } from '@/api/client';
import { configApi } from '@/api/modules/config';
import { initializeRuntime, readConnectionStartupDiagnostics, resetRuntimeInitialization, subscribeRuntimeReconnect } from '@/runtime/config';
import { observeLocalServiceRecovery } from '@/runtime/service-recovery';
import type { ConnectionStartupDiagnostics, StartupPhase } from '@/runtime/config';
import { Button } from '@/components/ui/button';
import { syncCloseToTrayPreference, syncAutoStartPreference, syncStartMinimizedPreference, syncSkipQuitConfirmationPreference, syncOnboardingCompleted, applyStartMinimized } from '@/runtime/desktop';
import { syncDesktopNotificationPreferences } from '@/runtime/desktop-notifications';
import { scheduleStartupUpdateCheck } from '@/runtime/updater';
import { finishPendingCenterMaintenanceBeforeAppReady } from '@/runtime/fullDataClearBootstrap';
import { useFullDataClearInteractionGate } from '@/hooks/useFullDataClearInteractionGate';
import { PreAppWindowFrame } from '@/components/layout/PreAppWindowFrame';
import { getErrorMessage } from '@/utils/error-handler';
import { measureStartupStep, startStartupSpan } from '@/runtime/startup-diagnostics';
import { buildStartupReport, type StartupFailure } from '@/runtime/startup-report';

export const RuntimeBootstrap: React.FC = () => {
  const { t } = useTranslation('app');
  const [ready, setReady] = useState(false);
  const [connectionEntry, setConnectionEntry] = useState<'welcome' | 'location' | null>(null);
  const [error, setError] = useState<string | null>(null);
  const errorKey = error ? connectionErrorKey(error) : null;
  const displayedError = errorKey ? t(errorKey) : error;
  const [diagnostics, setDiagnostics] = useState<ConnectionStartupDiagnostics | null>(null);
  const [failure, setFailure] = useState<StartupFailure | null>(null);
  const [diagnosticsCopied, setDiagnosticsCopied] = useState(false);
  const [phase, setPhase] = useState<StartupPhase>('connecting');
  const [offline, setOffline] = useState<{ descriptor: OfflineConnection; name: string; address: string } | null>(null);
  const [offlineOpen, setOfflineOpen] = useState(false);
  const [connecting, setConnecting] = useState(true);
  const retryPending = useRef(false);
  const bootstrapGeneration = useRef(0);
  const logExcerptRef = useRef<HTMLPreElement>(null);
  const { gate: fullDataClearGate, markRetrying: markFullDataClearRetrying } = (
    useFullDataClearInteractionGate()
  );

  const report = useMemo(() => displayedError && failure
    ? buildStartupReport(t, displayedError, diagnostics, failure) : null,
  [diagnostics, displayedError, failure, t]);
  const diagnosticText = report?.text ?? '';

  const copyDiagnostics = useCallback(async () => {
    if (!diagnosticText || !navigator.clipboard) {
      return;
    }

    try {
      await navigator.clipboard.writeText(diagnosticText);
      setDiagnosticsCopied(true);
      window.setTimeout(() => setDiagnosticsCopied(false), 1600);
    } catch {
      setDiagnosticsCopied(false);
    }
  }, [diagnosticText]);

  const bootstrap = useCallback(async (
    releaseInteractionGateWhenNotPending = false,
  ) => {
    const owner = ++bootstrapGeneration.current;
    const current = () => owner === bootstrapGeneration.current;
    const finishStartup = startStartupSpan('desktop.bootstrap');
    const startedAtMs = Date.now();
    const started = performance.now();
    let failurePhase = 'profiles';
    let connectionStarted = false;
    let startupOutcome: 'ready' | 'failed' | 'cancelled' = 'cancelled';
    setError(null);
    setDiagnostics(null);
    setFailure(null);
    setDiagnosticsCopied(false);
    setReady(false);
    setConnecting(true);
    setPhase('connecting');
    let profile: ConnectionProfile | undefined;
    try {
      const profiles = await measureStartupStep('desktop.profiles', listConnectionProfiles);
      if (!current()) return;
      if (!profiles.state.active_profile_id) { setConnectionEntry('welcome'); startupOutcome = 'ready'; return; }
      profile = profiles.state.profiles.find((item) => item.id === profiles.state.active_profile_id);
      if (!profile) throw new Error('Active connection profile is missing');
      failurePhase = 'connecting';
      connectionStarted = true;
      const runtime = await measureStartupStep('desktop.connection', () => initializeRuntime((p) => { if (current()) { failurePhase = p; setPhase(p); } }));
      if (!current()) return;
      if (!runtime.serverId || !runtime.contentEpoch) throw new Error('Center identity is missing');
      setOfflineOpen(false);
      setOffline(null);
      failurePhase = 'offline_snapshot';
      await invalidateOfflineConnection();
      if (!current()) return;
      setCenterStorageScope(runtime.serverId, runtime.contentEpoch);
      configureApiClient({
        baseUrl: runtime.apiBaseUrl,
        sessionToken: runtime.sessionToken,
      });
      failurePhase = 'recovering_maintenance';
      await measureStartupStep('desktop.maintenance', () => finishPendingCenterMaintenanceBeforeAppReady((nextPhase) => { if (current()) setPhase(nextPhase); }, {
        releaseInteractionGateWhenNotPending,
      }));
      if (!current()) return;
      failurePhase = 'offline_snapshot';
      try {
        await measureStartupStep('desktop.offline_snapshot', confirmOfflineConnection);
      } catch (failure) {
        // Optional snapshot persistence must not prevent a verified live connection.
        if (failure !== 'offline_snapshot_unavailable') throw failure;
      }
      if (!current()) return;
      setPhase('connecting');
      failurePhase = 'config';
      try {
        const response = await measureStartupStep('desktop.config', () => fetchSharedSystemConfig(configApi.get, true));
        if (!current()) return;
        const prefs = response.data?.preferences;
        const devicePrefs = readDevicePreferences();
        await syncCloseToTrayPreference(devicePrefs.close_to_tray_enabled);
        await syncOnboardingCompleted(prefs?.onboarding_completed ?? false);
        try {
          await syncAutoStartPreference(devicePrefs.auto_start_enabled);
        } catch {
          toast.error(i18n.t('settings.autoStartSyncFailed', { ns: 'app' }));
        }
        await syncStartMinimizedPreference(devicePrefs.start_minimized);
        await syncSkipQuitConfirmationPreference(devicePrefs.skip_quit_confirmation);
        syncDesktopNotificationPreferences(devicePrefs);
        await applyStartMinimized();
        void scheduleStartupUpdateCheck({
          onUpdateAvailable: (result) => {
            if (!result.update) {
              return;
            }

            toast.info(i18n.t('settings.updates.availableToast', {
              ns: 'app',
              version: result.update.version,
            }));
          },
        });
      } catch {
        // Config unavailable: keep the previous hide-to-tray fallback instead of
        // the not-onboarded default (which quits immediately on window close).
        await syncOnboardingCompleted(true);
        await syncCloseToTrayPreference(true);
        syncDesktopNotificationPreferences(null);
      }
      if (current()) { startupOutcome = 'ready'; setReady(true); }
    } catch (err) {
      if (!current()) return;
      startupOutcome = 'failed';
      setConnectionEntry(null);
      const message = getErrorMessage(err)
        ?? (typeof err === 'string' ? err : i18n.t('bootstrap.initializeFailedFallback', { ns: 'app' }));
      const failedAtMs = Date.now();
      setFailure({ phase: failurePhase, startedAtMs, failedAtMs, durationMs: Math.round(performance.now() - started) });
      setError(message);
      const detail = connectionStarted ? await readConnectionStartupDiagnostics() : null;
      if (!current()) return;
      // A recovery or profile switch may have started another native attempt meanwhile.
      setDiagnostics(detail && detail.startedAtMs >= startedAtMs && detail.startedAtMs <= failedAtMs
        && detail.mode === profile?.mode ? detail : null);
      let saved: OfflineConnection | null = null;
      if (profile) {
        try { saved = await readOfflineConnection(profile); }
        catch { /* Untrusted or unavailable descriptors cannot authorize an offline view. */ }
      }
      if (!current()) return;
      if (saved && profile) {
        try {
          openOfflineConnection(saved);
          setOffline({ descriptor: saved, name: profile.mode === 'remote' ? profile.name : i18n.t('connections.local', { ns: 'app' }), address: profile.mode === 'remote' ? profile.api_base_url : '' });
        } catch {
          setOffline(null);
          setOfflineOpen(false);
        }
      } else {
        setOffline(null);
        setOfflineOpen(false);
      }
    } finally {
      finishStartup(startupOutcome);
      if (current()) { setConnecting(false); retryPending.current = false; }
    }
  }, []);

  const startFirstConnection = async (profileId: string) => {
    const owner = bootstrapGeneration.current;
    await selectConnectionProfile(profileId);
    if (owner === bootstrapGeneration.current) await bootstrap();
  };
  const finishFirstConnection = useCallback(() => setConnectionEntry(null), []);

  const reconnect = useCallback(() => {
    if (retryPending.current || connecting) return;
    retryPending.current = true;
    resetRuntimeInitialization();
    void bootstrap();
  }, [bootstrap, connecting]);

  const changeConnection = useCallback(() => {
    bootstrapGeneration.current += 1;
    resetRuntimeInitialization();
    retryPending.current = false;
    setConnecting(false);
    setOfflineOpen(false);
    setConnectionEntry('location');
  }, []);

  useEffect(() => {
    if (!offlineOpen || connecting) return;
    const timer = window.setTimeout(reconnect, 30_000);
    window.addEventListener('online', reconnect);
    return () => { window.clearTimeout(timer); window.removeEventListener('online', reconnect); };
  }, [offlineOpen, connecting, reconnect]);

  useEffect(() => {
    const unsubscribe = subscribeRuntimeReconnect(() => { void bootstrap(); });
    const stopObserving = observeLocalServiceRecovery();
    void bootstrap();
    return () => { stopObserving(); unsubscribe(); bootstrapGeneration.current += 1; };
  }, [bootstrap]);

  useEffect(() => {
    if (!ready || fullDataClearGate.status !== 'idle') return;
    let current = true;
    let pending = false;
    const inspect = async () => {
      if (!current || pending) return;
      pending = true;
      try { await recoverPendingCenterMaintenance(); }
      catch { /* Temporary read failures retry here; admitted maintenance owns its visible state. */ }
      finally { pending = false; }
    };
    const timer = window.setInterval(() => { void inspect(); }, 10_000);
    const wake = () => { void inspect(); };
    window.addEventListener(APP_EVENTS.CENTER_STATE_CHANGED, wake);
    window.addEventListener('focus', wake);
    return () => { current = false; window.clearInterval(timer); window.removeEventListener(APP_EVENTS.CENTER_STATE_CHANGED, wake); window.removeEventListener('focus', wake); };
  }, [ready, fullDataClearGate.status]);

  useEffect(() => {
    if (error && diagnostics?.logExcerpt && logExcerptRef.current) {
      logExcerptRef.current.scrollTop = logExcerptRef.current.scrollHeight;
    }
  }, [diagnostics?.logExcerpt, error]);

  if (connectionEntry || ready) {
    return <SampleSetupScope>
      {connectionEntry && <PreAppWindowFrame>
        <ConnectionOnboarding
          initialStep={connectionEntry}
          offerDemo={connectionEntry === 'welcome' && !connecting && !ready}
          onBack={error ? () => setConnectionEntry(null) : undefined}
          onActivate={connectionEntry === 'welcome' ? startFirstConnection : undefined}
          progress={ready ? 'preparing' : connecting ? 'connecting' : undefined}
        />
      </PreAppWindowFrame>}
      {ready && <CenterMaintenanceBoundary gate={fullDataClearGate} onRetry={() => {
        markFullDataClearRetrying();
        void recoverPendingCenterMaintenance(true).catch(() => { /* The maintenance owner exposes the retry result. */ });
      }}>
        <FirstConnectionHandoff.Provider value={connectionEntry ? finishFirstConnection : null}>
          <div hidden={Boolean(connectionEntry)}><App /></div>
        </FirstConnectionHandoff.Provider>
      </CenterMaintenanceBoundary>}
    </SampleSetupScope>;
  }

  if (offlineOpen && offline) return <PreAppWindowFrame><OfflineChatView
    key={`${offline.descriptor.profileId}:${offline.descriptor.contentEpoch}`}
    {...offline}
    reconnecting={connecting}
    onReconnect={reconnect}
    onChangeConnection={changeConnection}
  /></PreAppWindowFrame>;

  if (error) {
    const hasLogExcerpt = Boolean(report?.logExcerpt.trim());
    const recoveringMaintenance = phase === 'recovering_maintenance';

    return (
      <PreAppWindowFrame>
        <div className="flex min-h-full items-center justify-center px-4 py-8 text-foreground">
          <section className="w-full max-w-4xl rounded-md border border-border bg-card p-6 text-left shadow-xs">
            <div className="mb-4 flex flex-wrap gap-2">
              <Button variant="outline" onClick={changeConnection}>{t('connections.change')}</Button>
              <ClientResetAction />
            </div>
            {offline && <div className="mb-5 rounded-md border border-border bg-muted/40 p-4">
              <p className="mb-3 text-sm text-muted-foreground">{t('offline.available')}</p>
              <Button variant="outline" disabled={connecting} onClick={() => setOfflineOpen(true)}>{t('offline.open')}</Button>
            </div>}
            <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
              <div className="min-w-0 space-y-2">
                <h1 className="text-xl font-semibold">
                  {t(offline ? 'offline.connectionUnavailable' : recoveringMaintenance ? 'bootstrap.maintenanceRecoveryFailed' : 'bootstrap.startupFailed')}
                </h1>
                <p className="text-sm text-muted-foreground">
                  {t(offline ? 'offline.networkUnavailable' : recoveringMaintenance ? 'bootstrap.maintenanceRecoveryHint' : 'bootstrap.diagnosticsHint')}
                </p>
              </div>
              <div className="flex shrink-0 flex-wrap gap-2">
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => void copyDiagnostics()}
                  disabled={!diagnosticText}
                >
                  <Copy className="h-4 w-4" />
                  {diagnosticsCopied ? t('bootstrap.copiedDiagnostics') : t('bootstrap.copyDiagnostics')}
                </Button>
                <Button
                  type="button"
                  onClick={reconnect}
                  disabled={connecting}
                >
                  <RotateCw className="h-4 w-4" />
                  {t('bootstrap.retry')}
                </Button>
              </div>
            </div>

            <div className="mt-6 space-y-5">
              <div className="space-y-2">
                <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                  {t('bootstrap.summaryLabel')}
                </p>
                <pre className="m-0 whitespace-pre-wrap wrap-break-word rounded-md border border-destructive/30 bg-destructive/5 p-3 font-mono text-xs leading-5 text-destructive">
                  {report?.summary}
                </pre>
              </div>

              {report && <dl className="grid grid-cols-1 gap-x-6 gap-y-3 text-xs sm:grid-cols-2">
                {report.metadata.map(([label, value]) => <div key={label} className="min-w-0">
                  <dt className="text-muted-foreground">{label}</dt>
                  <dd className="mt-1 break-all font-mono">{value}</dd>
                </div>)}
              </dl>}

              {report?.logPath ? (
                <div className="space-y-2">
                  <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                    {t('bootstrap.logPathLabel')}
                  </p>
                  <p className="break-all rounded-md border border-border bg-muted/40 px-3 py-2 font-mono text-xs text-muted-foreground">
                    {report.logPath}
                  </p>
                </div>
              ) : null}

              <div className="space-y-2">
                <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                  {report?.logLabel}
                </p>
                {report?.logNotice && <p className="text-xs text-muted-foreground">{report.logNotice}</p>}
                {hasLogExcerpt ? (
                  <pre
                    ref={logExcerptRef}
                    className="m-0 max-h-[48vh] overflow-auto whitespace-pre-wrap wrap-break-word rounded-md border border-border bg-muted/40 p-3 font-mono text-xs leading-5 text-muted-foreground"
                  >
                    {report?.logExcerpt}
                  </pre>
                ) : (
                  <p className="rounded-md border border-border bg-muted/40 px-3 py-2 text-sm text-muted-foreground">
                    {report?.logReadError || t('bootstrap.noLogAvailable')}
                  </p>
                )}
              </div>
            </div>
          </section>
        </div>
      </PreAppWindowFrame>
    );
  }

  return (
    <PreAppWindowFrame>
      <div className="flex min-h-full flex-col items-center justify-center gap-3">
        <div className="h-6 w-6 animate-spin rounded-full border-2 border-muted-foreground border-t-transparent" />
        <p className="text-sm text-muted-foreground">{t(`bootstrap.phase.${phase}`, t('bootstrap.starting'))}</p>
      </div>
    </PreAppWindowFrame>
  );
};
