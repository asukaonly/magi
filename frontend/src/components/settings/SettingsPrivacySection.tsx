import { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  ArrowUpRight,
  FlaskConical,
  KeyRound,
  Plus,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  X,
} from 'lucide-react';

import {
  configApi,
  DEFAULT_SYSTEM_CONFIG,
  type PrivacyFilterConfig,
  type PrivacyFilterTestResult,
  type SecurityStatusData,
  type SystemConfig,
} from '@/api/modules/config';
import { LabeledSelectField } from '@/components/settings/form-fields';
import {
  SettingsGroup,
  SettingsSectionShell,
  SettingsSwitchRow,
} from '@/components/settings/SettingsSectionPrimitives';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { cn } from '@/lib/utils';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { getRuntimeGeneration, getRuntimeConfig } from '@/runtime/config';

interface SettingsPrivacySectionProps {
  draftConfig: SystemConfig;
  savedPrivacyFilter?: PrivacyFilterConfig;
  patchDraftConfig: (updater: (draft: SystemConfig) => void) => void;
  onNavigateToMemoryData?: () => void;
  onNavigateToMemorySources?: () => void;
}

const KNOWN_SECRET_BACKENDS = new Set([
  'macos_keychain',
  'windows_credential_manager',
  'linux_secret_service',
  'protected_file_fallback',
  'memory',
]);

function formatCenterTarget(): { isRemote: boolean; host: string | null } {
  const runtime = getRuntimeConfig();
  if (runtime.mode !== 'remote') {
    return { isRemote: false, host: null };
  }
  try {
    const parsed = new URL(runtime.apiBaseUrl);
    return { isRemote: true, host: parsed.host || runtime.apiBaseUrl };
  } catch {
    return { isRemote: true, host: runtime.apiBaseUrl };
  }
}

function privacyFiltersEqual(
  left: PrivacyFilterConfig | undefined,
  right: PrivacyFilterConfig | undefined,
): boolean {
  if (!left || !right) {
    return left === right;
  }
  return (
    left.enabled === right.enabled
    && left.default_action === right.default_action
    && left.redact_cloud_egress === right.redact_cloud_egress
    && left.blocked_domain_patterns.length === right.blocked_domain_patterns.length
    && left.blocked_path_patterns.length === right.blocked_path_patterns.length
    && left.blocked_domain_patterns.every((item, idx) => item === right.blocked_domain_patterns[idx])
    && left.blocked_path_patterns.every((item, idx) => item === right.blocked_path_patterns[idx])
  );
}

function PatternListEditor({
  title,
  description,
  patterns,
  placeholder,
  addLabel,
  restoreLabel,
  emptyLabel,
  removeAriaPrefix,
  canRestoreDefaults,
  onAdd,
  onRemove,
  onRestoreDefaults,
}: {
  title: string;
  description: string;
  patterns: string[];
  placeholder: string;
  addLabel: string;
  restoreLabel: string;
  emptyLabel: string;
  removeAriaPrefix: string;
  canRestoreDefaults: boolean;
  onAdd: (pattern: string) => void;
  onRemove: (pattern: string) => void;
  onRestoreDefaults: () => void;
}) {
  const [inputValue, setInputValue] = useState('');

  const submitPattern = () => {
    const trimmed = inputValue.trim();
    if (!trimmed) {
      return;
    }
    onAdd(trimmed);
    setInputValue('');
  };

  return (
    <div className="space-y-3 rounded-lg bg-[hsl(var(--settings-shell-elevated)/0.44)] p-4 shadow-[inset_0_0_0_1px_hsl(var(--settings-subnav-border)/0.24)]">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="space-y-0.5">
          <div className="text-sm font-medium text-foreground">{title}</div>
          <p className="text-xs leading-5 text-muted-foreground">{description}</p>
        </div>
        {canRestoreDefaults ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-8 px-2.5 text-xs text-muted-foreground hover:text-foreground"
            onClick={onRestoreDefaults}
          >
            <RotateCcw className="mr-1.5 h-3.5 w-3.5" />
            {restoreLabel}
          </Button>
        ) : null}
      </div>

      <div className="flex gap-2">
        <Input
          aria-label={title}
          value={inputValue}
          placeholder={placeholder}
          onChange={(event) => setInputValue(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault();
              submitPattern();
            }
          }}
          className="h-9 flex-1 bg-background/80 text-sm"
        />
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="h-9 shrink-0 px-3"
          onClick={submitPattern}
          disabled={!inputValue.trim()}
        >
          <Plus className="mr-1 h-3.5 w-3.5" />
          {addLabel}
        </Button>
      </div>

      {patterns.length === 0 ? (
        <p className="text-xs text-muted-foreground">{emptyLabel}</p>
      ) : (
        <div className="flex flex-wrap gap-1.5">
          {patterns.map((pattern) => (
            <span
              key={pattern}
              className="inline-flex items-center gap-1 rounded-md bg-background/85 px-2.5 py-1 font-mono text-xs text-foreground shadow-[inset_0_0_0_1px_hsl(var(--settings-subnav-border)/0.34)]"
            >
              <span>{pattern}</span>
              <button
                type="button"
                aria-label={`${removeAriaPrefix} ${pattern}`}
                onClick={() => onRemove(pattern)}
                className="rounded-sm p-0.5 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

export function SettingsPrivacySection({
  draftConfig,
  savedPrivacyFilter,
  patchDraftConfig,
  onNavigateToMemoryData,
  onNavigateToMemorySources,
}: SettingsPrivacySectionProps) {
  const { t } = useTranslation('app');
  const [securityStatus, setSecurityStatus] = useState<SecurityStatusData | null>(null);
  const [statusLoading, setStatusLoading] = useState(true);
  const [statusError, setStatusError] = useState<string | null>(null);

  const [sampleUrl, setSampleUrl] = useState('');
  const [samplePath, setSamplePath] = useState('');
  const [sampleText, setSampleText] = useState('');
  const [testing, setTesting] = useState(false);
  const [testError, setTestError] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<PrivacyFilterTestResult | null>(null);

  const centerTarget = formatCenterTarget();

  const privacyFilter: PrivacyFilterConfig = useMemo(() => {
    const fallback = DEFAULT_SYSTEM_CONFIG.memory.privacy_filter ?? {
      enabled: true,
      default_action: 'local_only' as const,
      blocked_domain_patterns: [],
      blocked_path_patterns: [],
      redact_cloud_egress: true,
    };
    const current = draftConfig.memory.privacy_filter;
    return {
      enabled: current?.enabled ?? fallback.enabled,
      default_action: current?.default_action ?? fallback.default_action,
      blocked_domain_patterns: current?.blocked_domain_patterns ?? fallback.blocked_domain_patterns,
      blocked_path_patterns: current?.blocked_path_patterns ?? fallback.blocked_path_patterns,
      redact_cloud_egress: current?.redact_cloud_egress ?? fallback.redact_cloud_egress,
    };
  }, [draftConfig.memory.privacy_filter]);

  const hasUnsavedPrivacyChanges = useMemo(() => {
    if (!savedPrivacyFilter) {
      return true;
    }
    return !privacyFiltersEqual(privacyFilter, savedPrivacyFilter);
  }, [privacyFilter, savedPrivacyFilter]);

  const testScope = JSON.stringify([
    sampleUrl, samplePath, sampleText, privacyFilter, hasUnsavedPrivacyChanges,
    draftConfig.revision, getRuntimeGeneration(),
  ]);
  const ownTest = useRequestOwner(testScope);
  useEffect(() => {
    setTesting(false);
    setTestError(null);
    setTestResult(null);
  }, [testScope]);

  const loadSecurityStatus = useCallback(async () => {
    setStatusLoading(true);
    setStatusError(null);
    try {
      const data = await configApi.getSecurityStatus();
      setSecurityStatus(data);
    } catch (error: unknown) {
      setStatusError(error instanceof Error ? error.message : '');
    } finally {
      setStatusLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    setStatusLoading(true);
    setStatusError(null);
    void configApi
      .getSecurityStatus()
      .then((data) => {
        if (!active) return;
        setSecurityStatus(data);
      })
      .catch((error: unknown) => {
        if (!active) return;
        setStatusError(error instanceof Error ? error.message : '');
      })
      .finally(() => {
        if (active) setStatusLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const updatePrivacyFilter = useCallback(
    (updater: (next: PrivacyFilterConfig) => void) => {
      patchDraftConfig((draft) => {
        const current = draft.memory.privacy_filter ?? {
          enabled: true,
          default_action: 'local_only' as const,
          blocked_domain_patterns: [],
          blocked_path_patterns: [],
          redact_cloud_egress: true,
        };
        const next: PrivacyFilterConfig = {
          ...current,
          blocked_domain_patterns: [...current.blocked_domain_patterns],
          blocked_path_patterns: [...current.blocked_path_patterns],
        };
        updater(next);
        draft.memory.privacy_filter = next;
      });
    },
    [patchDraftConfig],
  );

  const handleRunRuleTest = async () => {
    if (!sampleUrl.trim() && !samplePath.trim() && !sampleText.trim()) {
      return;
    }
    const isCurrent = ownTest('test');
    setTestResult(null);
    setTesting(true);
    setTestError(null);
    try {
      const result = await configApi.testPrivacyFilter({
        url: sampleUrl.trim(),
        path: samplePath.trim(),
        sample_text: sampleText,
        ...(hasUnsavedPrivacyChanges ? { privacy_filter: privacyFilter } : {}),
      });
      if (isCurrent()) setTestResult(result);
    } catch (error: unknown) {
      if (isCurrent()) setTestError(error instanceof Error ? error.message : t('settings.privacy.tester.failed'));
    } finally {
      if (isCurrent()) setTesting(false);
    }
  };

  const secretStorage = securityStatus?.secret_storage ?? null;
  const backendLabel = secretStorage
    ? KNOWN_SECRET_BACKENDS.has(secretStorage.backend)
      ? t(`settings.privacy.securityStatus.backends.${secretStorage.backend}`)
      : secretStorage.backend
    : '';
  const storageBadgeLabel = secretStorage
    ? secretStorage.backend === 'memory'
      ? t('settings.privacy.securityStatus.badgeMemory')
      : secretStorage.secure
        ? t('settings.privacy.securityStatus.badgeSecure')
        : t('settings.privacy.securityStatus.badgeFallback')
    : '';

  const defaultDomains = securityStatus?.default_blocked_domain_patterns ?? [];
  const defaultPaths = securityStatus?.default_blocked_path_patterns ?? [];

  return (
    <SettingsSectionShell>
      <SettingsGroup
        title={t('settings.privacy.securityStatus.title')}
        description={t('settings.privacy.securityStatus.description')}
      >
        <div
          data-testid="privacy-secret-storage-card"
          className="rounded-lg bg-[hsl(var(--settings-shell-elevated)/0.54)] p-4 shadow-[inset_0_0_0_1px_hsl(var(--settings-subnav-border)/0.28)]"
        >
          {statusLoading ? (
            <p className="text-sm text-muted-foreground">{t('settings.privacy.securityStatus.loading')}</p>
          ) : statusError !== null ? (
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p role="alert" className="text-sm text-destructive">
                {statusError || t('settings.privacy.securityStatus.loadFailed')}
              </p>
              <Button type="button" variant="outline" size="sm" onClick={() => void loadSecurityStatus()}>
                <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
                {t('settings.actions.retry')}
              </Button>
            </div>
          ) : secretStorage ? (
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="flex min-w-0 items-start gap-3">
                <span
                  aria-hidden="true"
                  className={cn(
                    'mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-lg',
                    secretStorage.secure
                      ? 'bg-emerald-500/12 text-emerald-700 dark:text-status-success'
                      : 'bg-amber-500/15 text-amber-700 dark:text-status-warning',
                  )}
                >
                  {secretStorage.secure ? <ShieldCheck className="h-4 w-4" /> : <ShieldAlert className="h-4 w-4" />}
                </span>
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold text-foreground">{backendLabel}</span>
                    <Badge variant={secretStorage.secure ? 'secondary' : 'outline'}>
                      <KeyRound className="mr-1 h-3 w-3" />
                      {storageBadgeLabel}
                    </Badge>
                    {centerTarget.isRemote && centerTarget.host ? (
                      <Badge variant="outline" className="font-mono text-[11px]">
                        {t('settings.privacy.remoteCenterBadge', { host: centerTarget.host })}
                      </Badge>
                    ) : null}
                  </div>
                  <p className="text-xs leading-5 text-muted-foreground">{secretStorage.detail}</p>
                </div>
              </div>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-8 px-2.5 text-xs"
                onClick={() => void loadSecurityStatus()}
              >
                <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
                {t('settings.privacy.securityStatus.refresh')}
              </Button>
            </div>
          ) : null}
        </div>
      </SettingsGroup>

      <SettingsGroup
        title={t('settings.privacy.filter.title')}
        description={t('settings.privacy.filter.description')}
      >
        <div className="space-y-4">
          <SettingsSwitchRow
            title={t('settings.privacy.filter.enabledLabel')}
            description={t('settings.privacy.filter.enabledDesc')}
            ariaLabel={t('settings.privacy.filter.enabledLabel')}
            checked={privacyFilter.enabled}
            onCheckedChange={(checked) => updatePrivacyFilter((next) => {
              next.enabled = checked;
            })}
          />

          <div className="grid gap-4 rounded-lg px-1 py-2 sm:grid-cols-[minmax(0,1fr)_14rem] sm:items-center">
            <div className="space-y-1">
              <div className="text-sm font-medium leading-6 text-foreground">
                {t('settings.privacy.filter.defaultActionLabel')}
              </div>
              <p className="text-sm leading-6 text-muted-foreground">
                {t('settings.privacy.filter.defaultActionDesc')}
              </p>
            </div>
            <LabeledSelectField
              label=""
              ariaLabel={t('settings.privacy.filter.defaultActionLabel')}
              value={privacyFilter.default_action}
              disabled={!privacyFilter.enabled}
              options={[
                { label: t('settings.privacy.filter.actions.local_only'), value: 'local_only' },
                { label: t('settings.privacy.filter.actions.drop'), value: 'drop' },
              ]}
              onChange={(value) => updatePrivacyFilter((next) => {
                next.default_action = value === 'drop' ? 'drop' : 'local_only';
              })}
            />
          </div>

          <SettingsSwitchRow
            title={t('settings.privacy.filter.redactCloudLabel')}
            description={t('settings.privacy.filter.redactCloudDesc')}
            ariaLabel={t('settings.privacy.filter.redactCloudLabel')}
            checked={privacyFilter.redact_cloud_egress}
            onCheckedChange={(checked) => updatePrivacyFilter((next) => {
              next.redact_cloud_egress = checked;
            })}
          />

          <PatternListEditor
            title={t('settings.privacy.filter.domainsTitle')}
            description={t('settings.privacy.filter.domainsDesc')}
            patterns={privacyFilter.blocked_domain_patterns}
            placeholder={t('settings.privacy.filter.domainsPlaceholder')}
            addLabel={t('settings.privacy.filter.addPattern')}
            restoreLabel={t('settings.privacy.filter.restoreDefaults')}
            emptyLabel={t('settings.privacy.filter.emptyPatterns')}
            removeAriaPrefix={t('settings.privacy.filter.removePattern')}
            canRestoreDefaults={defaultDomains.length > 0}
            onAdd={(pattern) => updatePrivacyFilter((next) => {
              if (!next.blocked_domain_patterns.includes(pattern)) {
                next.blocked_domain_patterns.push(pattern);
              }
            })}
            onRemove={(pattern) => updatePrivacyFilter((next) => {
              next.blocked_domain_patterns = next.blocked_domain_patterns.filter((item) => item !== pattern);
            })}
            onRestoreDefaults={() => updatePrivacyFilter((next) => {
              next.blocked_domain_patterns = [...defaultDomains];
            })}
          />

          <PatternListEditor
            title={t('settings.privacy.filter.pathsTitle')}
            description={t('settings.privacy.filter.pathsDesc')}
            patterns={privacyFilter.blocked_path_patterns}
            placeholder={t('settings.privacy.filter.pathsPlaceholder')}
            addLabel={t('settings.privacy.filter.addPattern')}
            restoreLabel={t('settings.privacy.filter.restoreDefaults')}
            emptyLabel={t('settings.privacy.filter.emptyPatterns')}
            removeAriaPrefix={t('settings.privacy.filter.removePattern')}
            canRestoreDefaults={defaultPaths.length > 0}
            onAdd={(pattern) => updatePrivacyFilter((next) => {
              if (!next.blocked_path_patterns.includes(pattern)) {
                next.blocked_path_patterns.push(pattern);
              }
            })}
            onRemove={(pattern) => updatePrivacyFilter((next) => {
              next.blocked_path_patterns = next.blocked_path_patterns.filter((item) => item !== pattern);
            })}
            onRestoreDefaults={() => updatePrivacyFilter((next) => {
              next.blocked_path_patterns = [...defaultPaths];
            })}
          />

          <div
            data-testid="privacy-rule-tester"
            className="space-y-3 rounded-lg bg-[hsl(var(--settings-shell-elevated)/0.5)] p-4 shadow-[inset_0_0_0_1px_hsl(var(--settings-subnav-border)/0.28)]"
          >
            <div className="space-y-1">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-sm font-medium text-foreground">
                  <FlaskConical className="h-4 w-4 text-primary" />
                  <span>{t('settings.privacy.tester.title')}</span>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <Badge variant={hasUnsavedPrivacyChanges ? 'outline' : 'secondary'} className="text-[11px]">
                    {hasUnsavedPrivacyChanges
                      ? t('settings.privacy.tester.scopeDraft')
                      : t('settings.privacy.tester.scopeSaved')}
                  </Badge>
                  {centerTarget.isRemote && centerTarget.host ? (
                    <Badge variant="outline" className="font-mono text-[11px]">
                      {t('settings.privacy.remoteCenterBadge', { host: centerTarget.host })}
                    </Badge>
                  ) : null}
                </div>
              </div>
              <p className="text-xs leading-5 text-muted-foreground">{t('settings.privacy.tester.description')}</p>
            </div>

            <div className="grid gap-2.5 sm:grid-cols-2">
              <Input
                aria-label={t('settings.privacy.tester.urlLabel')}
                value={sampleUrl}
                placeholder={t('settings.privacy.tester.urlPlaceholder')}
                onChange={(event) => setSampleUrl(event.target.value)}
                className="h-9 bg-background/80 text-sm"
              />
              <Input
                aria-label={t('settings.privacy.tester.pathLabel')}
                value={samplePath}
                placeholder={t('settings.privacy.tester.pathPlaceholder')}
                onChange={(event) => setSamplePath(event.target.value)}
                className="h-9 bg-background/80 text-sm"
              />
            </div>

            <div className="flex gap-2">
              <Input
                aria-label={t('settings.privacy.tester.textLabel')}
                value={sampleText}
                placeholder={t('settings.privacy.tester.textPlaceholder')}
                onChange={(event) => setSampleText(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') {
                    event.preventDefault();
                    void handleRunRuleTest();
                  }
                }}
                className="h-9 flex-1 bg-background/80 text-sm"
              />
              <Button
                type="button"
                variant="secondary"
                size="sm"
                className="h-9 shrink-0 px-3.5"
                disabled={testing || (!sampleUrl.trim() && !samplePath.trim() && !sampleText.trim())}
                onClick={() => void handleRunRuleTest()}
              >
                {testing ? t('settings.privacy.tester.running') : t('settings.privacy.tester.run')}
              </Button>
            </div>

            {testError ? (
              <p role="alert" className="text-xs text-destructive">{testError}</p>
            ) : null}

            {testResult ? (
              <div
                data-testid="privacy-rule-tester-result"
                className="space-y-3 rounded-md bg-background/80 p-3 text-xs shadow-[inset_0_0_0_1px_hsl(var(--settings-subnav-border)/0.24)]"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/50 pb-2 text-[11px] text-muted-foreground">
                  <span>
                    {testResult.evaluated_rules === 'draft'
                      ? t('settings.privacy.tester.evaluatedDraft')
                      : t('settings.privacy.tester.evaluatedSaved')}
                  </span>
                </div>

                <div className="space-y-1.5">
                  <div className="font-medium text-foreground">
                    {t('settings.privacy.tester.ingestionQuestion')}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge
                      variant={testResult.action === 'allow' ? 'secondary' : 'default'}
                      className={cn(
                        testResult.action === 'drop' && 'bg-destructive text-destructive-foreground',
                        testResult.action === 'local_only' && 'bg-amber-600 text-white dark:status-warning',
                      )}
                    >
                      {t(`settings.privacy.tester.actions.${testResult.action}`)}
                    </Badge>
                    {testResult.matched_rule ? (
                      <span className="text-muted-foreground">
                        {t('settings.privacy.tester.matchedRule', { rule: testResult.matched_rule })}
                      </span>
                    ) : null}
                  </div>
                </div>

                <div className="space-y-1.5 border-t border-border/40 pt-2">
                  <div className="font-medium text-foreground">
                    {t('settings.privacy.tester.cloudEgressQuestion')}
                  </div>
                  <p className="leading-5 text-muted-foreground">
                    {t(`settings.privacy.tester.egressOutcomes.${testResult.cloud_egress_outcome}`)}
                  </p>
                  {testResult.cloud_egress_outcome === 'sent_redacted' && testResult.was_redacted ? (
                    <div className="space-y-1 pt-1">
                      <div className="font-medium text-foreground">{t('settings.privacy.tester.redactedPreview')}</div>
                      <p className="break-all rounded bg-muted/60 px-2 py-1 font-mono text-[11px] text-foreground">
                        {testResult.redacted_text}
                      </p>
                    </div>
                  ) : null}
                </div>

                <div className="space-y-1.5 border-t border-border/40 pt-2">
                  <div className="font-medium text-foreground">{t('settings.privacy.tester.recipientTitle')}</div>
                  <dl className="space-y-1">
                    {Object.entries(testResult.recipients).map(([recipient, boundary]) => (
                      <div key={recipient} className="flex flex-wrap justify-between gap-x-3">
                        <dt>{t(`settings.privacy.tester.recipientNames.${recipient}`)}</dt>
                        <dd className="text-muted-foreground">
                          {t(`settings.privacy.tester.recipientStatus.${boundary}`)}
                        </dd>
                      </div>
                    ))}
                  </dl>
                  <p className="leading-5 text-muted-foreground">{t('settings.privacy.tester.recipientHint')}</p>
                </div>
              </div>
            ) : null}
          </div>
        </div>
      </SettingsGroup>

      <SettingsGroup
        title={t('settings.ambientLookups.title')}
        description={t('settings.ambientLookups.description')}
      >
        <div className="space-y-1.5">
          <SettingsSwitchRow
            title={t('settings.ambientLookups.ipLocationLabel')}
            description={t('settings.ambientLookups.ipLocationDesc')}
            ariaLabel={t('settings.ambientLookups.ipLocationLabel')}
            checked={draftConfig.preferences.ambient_ip_location_enabled}
            onCheckedChange={(checked) => patchDraftConfig((draft) => {
              draft.preferences.ambient_ip_location_enabled = checked;
            })}
          />
          <SettingsSwitchRow
            title={t('settings.ambientLookups.manualEntryWeatherLabel')}
            description={t('settings.ambientLookups.manualEntryWeatherDesc')}
            ariaLabel={t('settings.ambientLookups.manualEntryWeatherLabel')}
            checked={draftConfig.preferences.manual_entry_weather_enrichment_enabled}
            onCheckedChange={(checked) => patchDraftConfig((draft) => {
              draft.preferences.manual_entry_weather_enrichment_enabled = checked;
            })}
          />
          <p className="px-1 pt-1 text-xs leading-5 text-muted-foreground">
            {t('settings.privacy.contextSentHint')}
          </p>
        </div>
      </SettingsGroup>

      <SettingsGroup
        title={t('settings.privacy.dataControl.title')}
        description={t('settings.privacy.dataControl.description')}
      >
        <SettingsSwitchRow
          title={t('settings.diagnostics.fullContentLoggingLabel')}
          description={t('settings.diagnostics.fullContentLoggingDesc')}
          ariaLabel={t('settings.diagnostics.fullContentLoggingLabel')}
          checked={draftConfig.diagnostics.full_content_logging_enabled}
          onCheckedChange={(checked) => patchDraftConfig((draft) => {
            draft.diagnostics.full_content_logging_enabled = checked;
          })}
        />

        <div className="flex flex-wrap gap-2.5 px-1 pt-1">
          {onNavigateToMemorySources ? (
            <Button type="button" variant="outline" size="sm" onClick={onNavigateToMemorySources}>
              <span>{t('settings.privacy.dataControl.forgetBySource')}</span>
              <ArrowUpRight className="ml-1.5 h-3.5 w-3.5" />
            </Button>
          ) : null}
          {onNavigateToMemoryData ? (
            <Button type="button" variant="outline" size="sm" onClick={onNavigateToMemoryData}>
              <span>{t('settings.privacy.dataControl.backupAndClear')}</span>
              <ArrowUpRight className="ml-1.5 h-3.5 w-3.5" />
            </Button>
          ) : null}
        </div>
      </SettingsGroup>
    </SettingsSectionShell>
  );
}
