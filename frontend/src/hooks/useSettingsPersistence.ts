import { hasEmbeddingConfigChanged } from '@/utils/embedding-config-change';
import { APP_EVENTS, dispatchCustomAppEvent } from '@/constants/events';
import { getRuntimeGeneration } from '@/runtime/config';
import { seedSystemConfigCache } from '@/runtime/config-read-cache';
import type { ConnectionSettingsController } from './useConnectionSettings';
import { getErrorMessage } from '@/utils/error-handler';
import { writeDevicePreferences } from '@/runtime/device-preferences';
import { type Dispatch, type SetStateAction, useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';

import { configApi, toCenterConfig, type SystemConfig } from '@/api/modules/config';
import { requireConfiguration } from '@/api/config-contract';
import { type ControlSettingsDTO, updateControlSettings } from '@/api/modules/control';
import { toolsApi, type ToolConfig } from '@/api/modules/tools';
import { syncAutoStartPreference, syncCloseToTrayPreference, syncSkipQuitConfirmationPreference, syncStartMinimizedPreference } from '@/runtime/desktop';
import { syncDesktopNotificationPreferences } from '@/runtime/desktop-notifications';
import type { ThemeMode, ThemeStyle, ThemeState } from '@/stores/theme';
import { useDesktopPreferencesStore } from '@/stores/desktop-preferences';
import type { ToolDraftMap, SettingsConflictTarget } from '@/types/settings';
import {
  acceptSavedDraft,
  diffFlatMaps,
  persistLanguageSelection,
  previewLanguageSelection,
  serialize,
} from '@/utils/settings-helpers';
import { validateLLMCustomProviderReadiness, type LLMValidationIssue } from '@/components/config-forms/llm-form-state';
import { validateMemoryL0Config, isEmbeddingIdleTimeoutValid } from '@/utils/memory-settings-validation';
import { validateDynamicConfigValue } from '@/components/config-forms/dynamic-config-specs';

interface UseSettingsPersistenceParams {
  connectionSettings: ConnectionSettingsController;
  savedConfig: SystemConfig;
  setSavedConfig: Dispatch<SetStateAction<SystemConfig>>;
  draftConfig: SystemConfig;
  setDraftConfig: Dispatch<SetStateAction<SystemConfig>>;
  savedControlSettings: ControlSettingsDTO | null;
  setSavedControlSettings: Dispatch<SetStateAction<ControlSettingsDTO | null>>;
  draftControlSettings: ControlSettingsDTO | null;
  setDraftControlSettings: Dispatch<SetStateAction<ControlSettingsDTO | null>>;
  savedToolDrafts: ToolDraftMap;
  setSavedToolDrafts: Dispatch<SetStateAction<ToolDraftMap>>;
  draftToolDrafts: ToolDraftMap;
  setDraftToolDrafts: Dispatch<SetStateAction<ToolDraftMap>>;
  savedThemeMode: ThemeMode;
  setSavedThemeMode: Dispatch<SetStateAction<ThemeMode>>;
  draftThemeMode: ThemeMode;
  setDraftThemeMode: Dispatch<SetStateAction<ThemeMode>>;
  savedThemeStyle: ThemeStyle;
  setSavedThemeStyle: Dispatch<SetStateAction<ThemeStyle>>;
  draftThemeStyle: ThemeStyle;
  setDraftThemeStyle: Dispatch<SetStateAction<ThemeStyle>>;
  tools: ToolConfig[];
  setThemeMode: ThemeState['setMode'];
  setThemeStyle: ThemeState['setStyle'];
  fetchTimelineStatuses: () => Promise<void>;
  loadPlugins: (options?: { silent?: boolean }) => Promise<void>;
  loadTools: (options?: { silent?: boolean }) => Promise<void>;
}

interface UseSettingsPersistenceReturn {
  saving: boolean;
  configConflict: SettingsConflictTarget | null;
  handleSaveChanges: () => Promise<void>;
  handleDiscardChanges: () => Promise<void>;
  embeddingPreflightPrompt: EmbeddingPreflightPrompt | null;
  confirmEmbeddingPreflight: () => void;
  cancelEmbeddingPreflight: () => void;
}

export interface EmbeddingPreflightPrompt {
  readyTotal: number;
  layers: string;
}

export function useSettingsPersistence({
  connectionSettings,
  savedConfig,
  setSavedConfig,
  draftConfig,
  setDraftConfig,
  savedControlSettings,
  setSavedControlSettings,
  draftControlSettings,
  setDraftControlSettings,
  savedToolDrafts,
  setSavedToolDrafts,
  draftToolDrafts,
  setDraftToolDrafts,
  savedThemeMode,
  setSavedThemeMode,
  draftThemeMode,
  setDraftThemeMode,
  savedThemeStyle,
  setSavedThemeStyle,
  draftThemeStyle,
  setDraftThemeStyle,
  tools,
  setThemeMode,
  setThemeStyle,
  fetchTimelineStatuses,
  loadPlugins,
  loadTools,
}: UseSettingsPersistenceParams): UseSettingsPersistenceReturn {
  const { t } = useTranslation('app');
  const autoStartSyncFailed = useDesktopPreferencesStore(state => state.autoStartSyncFailed);
  const [saving, setSaving] = useState(false);
  const [configConflict, setConfigConflict] = useState<SettingsConflictTarget | null>(null);
  const previousToolBaselines = useRef(savedToolDrafts);
  useEffect(() => {
    const previous = previousToolBaselines.current;
    previousToolBaselines.current = savedToolDrafts;
    setConfigConflict((current) => {
      if (!current?.startsWith('tool:')) return current;
      const name = current.slice(5);
      return previous[name]?.revision !== savedToolDrafts[name]?.revision ? null : current;
    });
  }, [savedToolDrafts]);
  useEffect(() => { setConfigConflict(current => current === 'config' ? null : current); }, [savedConfig.revision]);
  useEffect(() => { setConfigConflict(current => current === 'control' ? null : current); }, [savedControlSettings?.revision]);
  const savingRef = useRef(false);
  const currentThemeRef = useRef(draftThemeMode);
  currentThemeRef.current = draftThemeMode;
  const currentThemeStyleRef = useRef(draftThemeStyle);
  currentThemeStyleRef.current = draftThemeStyle;
  const [embeddingPreflightPrompt, setEmbeddingPreflightPrompt] = useState<EmbeddingPreflightPrompt | null>(null);
  const embeddingPreflightResolverRef = useRef<((confirmed: boolean) => void) | null>(null);

  useEffect(() => () => {
    embeddingPreflightResolverRef.current?.(false);
    embeddingPreflightResolverRef.current = null;
  }, []);

  const requestEmbeddingPreflightConfirmation = useCallback((prompt: EmbeddingPreflightPrompt) => {
    return new Promise<boolean>((resolve) => {
      embeddingPreflightResolverRef.current = resolve;
      setEmbeddingPreflightPrompt(prompt);
    });
  }, []);

  const resolveEmbeddingPreflightConfirmation = useCallback((confirmed: boolean) => {
    embeddingPreflightResolverRef.current?.(confirmed);
    embeddingPreflightResolverRef.current = null;
    setEmbeddingPreflightPrompt(null);
  }, []);

  const confirmEmbeddingPreflight = useCallback(() => {
    resolveEmbeddingPreflightConfirmation(true);
  }, [resolveEmbeddingPreflightConfirmation]);

  const cancelEmbeddingPreflight = useCallback(() => {
    resolveEmbeddingPreflightConfirmation(false);
  }, [resolveEmbeddingPreflightConfirmation]);

  const formatLlmValidationIssue = useCallback((issue: LLMValidationIssue): string => {
    const serviceLabel = t(`settings.llmValidation.services.${issue.serviceName}`);
    if (issue.code === 'customScenarioModelMissing' && issue.scenario && issue.model) {
      return t('settings.llmValidation.customScenarioModelMissing', {
        provider: issue.providerName,
        scenario: t(`settings.llmValidation.scenarios.${issue.scenario}`),
        model: issue.model,
        service: serviceLabel,
      });
    }
    return t('settings.llmValidation.customServiceModelRequired', {
      provider: issue.providerName,
      service: serviceLabel,
    });
  }, [t]);

  const handleSaveChanges = useCallback(async () => {
    if (savingRef.current) return;
    const llmValidationIssue = validateLLMCustomProviderReadiness(draftConfig.llm)[0];
    if (llmValidationIssue) {
      toast.warning(formatLlmValidationIssue(llmValidationIssue));
      return;
    }
    if (!isEmbeddingIdleTimeoutValid(draftConfig.memory.embedding.local.idle_timeout_seconds)) {
      toast.warning(t('settings.memory.validation.embeddingIdleTimeout'));
      return;
    }
    const memoryL0ValidationIssue = validateMemoryL0Config(draftConfig.memory.l0);
    if (memoryL0ValidationIssue) {
      toast.warning(t(`settings.memory.validation.${memoryL0ValidationIssue}`));
      return;
    }

    // Validate all changed dynamic fields before performing any persistence.
    for (const tool of tools) {
      const saved = savedToolDrafts[tool.name]?.values ?? tool.current_values;
      const draft = draftToolDrafts[tool.name]?.values ?? saved;
      const updates = diffFlatMaps(saved, draft);
      for (const spec of tool.config_specs) {
        const paths = spec.is_template
          ? tool.providers.map(provider => spec.path.replace('{provider}', provider.name))
          : [spec.path];
        for (const path of paths) {
          if (!(path in updates)) continue;
          const issue = validateDynamicConfigValue(spec, updates[path]);
          if (issue) {
            toast.warning(t('settings.dynamicValidation.fieldInvalid', { field: spec.description, reason: t(`settings.dynamicValidation.${issue}`) }));
            return;
          }
        }
      }
    }

    const connectionSnapshot = connectionSettings.capture();
    const connectionIssue = connectionSettings.validate(connectionSnapshot);
    if (connectionIssue) { toast.warning(connectionIssue); return; }

    const owner = getRuntimeGeneration();
    savingRef.current = true;
    setSaving(true);
    let configWritePending: SettingsConflictTarget | null = null;
    try {
      const configDirty = serialize(savedConfig) !== serialize(draftConfig);
      const centerConfigDirty = serialize(toCenterConfig(savedConfig)) !== serialize(toCenterConfig(draftConfig));
      const languageChanged = savedConfig.preferences.language !== draftConfig.preferences.language;
      const controlDirty = serialize(savedControlSettings) !== serialize(draftControlSettings);
      const toolsDirty = serialize(savedToolDrafts) !== serialize(draftToolDrafts);
      const themeDirty = savedThemeMode !== draftThemeMode;
      const themeStyleDirty = savedThemeStyle !== draftThemeStyle;
      let autoStartApplied = true;
      let persistedConfig = structuredClone(draftConfig);

      if (centerConfigDirty && hasEmbeddingConfigChanged(savedConfig, draftConfig)) {
        const preflight = await configApi.embeddingPreflight(draftConfig);
        const warningLayers = preflight.warnings.map((warning) =>
          t(`settings.memory.vector.layers.${warning.layer}`)
        );
        const uniqueWarningLayers = Array.from(new Set(warningLayers)).join(', ');
        if (preflight.severity === 'strong') {
          const confirmed = await requestEmbeddingPreflightConfirmation({
            readyTotal: preflight.ready_total,
            layers: uniqueWarningLayers,
          });
          if (!confirmed) {
            return;
          }
        } else if (preflight.severity === 'soft') {
          toast.warning(t('settings.memory.vector.preflightSoftWarning', {
            count: preflight.ready_total,
            layers: uniqueWarningLayers,
          }));
        }
      }
      if (centerConfigDirty) {
        configWritePending = 'config';
        const response = await configApi.update({ ...draftConfig, revision: savedConfig.revision });
        persistedConfig = structuredClone(requireConfiguration(response));
        configWritePending = null;
      }

      if (configDirty) {
        writeDevicePreferences(draftConfig.preferences);
        persistedConfig.preferences.language = draftConfig.preferences.language;
        // The response contains current device values; apply the submitted snapshot.
        for (const key of [
          'close_to_tray_enabled', 'desktop_notifications_enabled',
          'desktop_notification_previews_enabled', 'auto_start_enabled',
          'start_minimized', 'skip_quit_confirmation',
        ] as const) persistedConfig.preferences[key] = draftConfig.preferences[key];
        seedSystemConfigCache(persistedConfig, owner);
        setSavedConfig(structuredClone(persistedConfig));
        setDraftConfig(current => ({ ...acceptSavedDraft(current, draftConfig, persistedConfig), revision: persistedConfig.revision }));
        const before = savedConfig.preferences;
        const after = persistedConfig.preferences;
        if (before.communication_language !== after.communication_language && owner === getRuntimeGeneration()) {
          dispatchCustomAppEvent(APP_EVENTS.CENTER_STATE_CHANGED, { resource: 'personas' });
        }
        await Promise.all([
          before.close_to_tray_enabled !== after.close_to_tray_enabled && syncCloseToTrayPreference(after.close_to_tray_enabled),
          before.start_minimized !== after.start_minimized && syncStartMinimizedPreference(after.start_minimized),
          before.skip_quit_confirmation !== after.skip_quit_confirmation && syncSkipQuitConfirmationPreference(after.skip_quit_confirmation),
        ]);
        if (before.desktop_notifications_enabled !== after.desktop_notifications_enabled ||
            before.desktop_notification_previews_enabled !== after.desktop_notification_previews_enabled) {
          syncDesktopNotificationPreferences(after);
        }
      }

      if (savedConfig.preferences.auto_start_enabled !== draftConfig.preferences.auto_start_enabled || autoStartSyncFailed) {
        try {
          await syncAutoStartPreference(persistedConfig.preferences.auto_start_enabled);
        } catch {
          autoStartApplied = false;
          toast.error(t('settings.autoStartSyncFailed'));
        }
      }

      if (controlDirty && draftControlSettings) {
        configWritePending = 'control';
        const persistedControlSettings = await updateControlSettings({ ...draftControlSettings, revision: savedControlSettings?.revision ?? '' });
        configWritePending = null;
        setSavedControlSettings(structuredClone(persistedControlSettings));
        setDraftControlSettings(current => current ? ({ ...acceptSavedDraft(current, draftControlSettings, persistedControlSettings), revision: persistedControlSettings.revision }) : current);
      }

      if (toolsDirty) {
        for (const tool of tools) {
          const savedSnapshot = savedToolDrafts[tool.name] ?? { revision: tool.revision, enabled: tool.enabled, values: tool.current_values };
          const draftSnapshot = draftToolDrafts[tool.name] ?? savedSnapshot;
          const updates = diffFlatMaps(savedSnapshot.values || {}, draftSnapshot.values || {});
          const enabledChanged = savedSnapshot.enabled !== draftSnapshot.enabled;
          if (Object.keys(updates).length === 0 && !enabledChanged) {
            continue;
          }
          configWritePending = `tool:${tool.name}`;
          const persistedTool = await toolsApi.updateToolConfig(tool.name, {
            updates,
            revision: savedSnapshot.revision,
            enabled: enabledChanged ? draftSnapshot.enabled : undefined,
          });
          configWritePending = null;
          const canonical = { revision: persistedTool.revision, enabled: persistedTool.enabled, values: persistedTool.current_values };
          setSavedToolDrafts(current => ({ ...current, [tool.name]: structuredClone(canonical) }));
          setDraftToolDrafts(current => ({
            ...current,
            [tool.name]: { ...acceptSavedDraft(current[tool.name] ?? draftSnapshot, draftSnapshot, canonical), revision: canonical.revision },
          }));
        }
      }

      if (themeDirty) {
        setThemeMode(draftThemeMode, { persist: true });
        if (currentThemeRef.current !== draftThemeMode) {
          setThemeMode(currentThemeRef.current, { persist: false });
        }
        setSavedThemeMode(draftThemeMode);
      }
      if (themeStyleDirty) {
        setThemeStyle(draftThemeStyle, { persist: true });
        if (currentThemeStyleRef.current !== draftThemeStyle) {
          setThemeStyle(currentThemeStyleRef.current, { persist: false });
        }
        setSavedThemeStyle(draftThemeStyle);
      }
      if (languageChanged) {
        persistLanguageSelection(persistedConfig.preferences.language);
        await previewLanguageSelection(persistedConfig.preferences.language);
      }

      await connectionSettings.save(connectionSnapshot);

      if (toolsDirty) void loadTools({ silent: true });
      if (serialize(savedConfig.timeline) !== serialize(draftConfig.timeline)) {
        void fetchTimelineStatuses();
        void loadPlugins({ silent: true });
      }

      if (autoStartApplied) toast.success(t('settings.saveSuccess'));
    } catch (error: unknown) {
      const conflict = configWritePending && typeof error === 'object' && error !== null
        && 'status' in error && (error.status === 409 || error.status === 428);
      if (conflict && configWritePending) setConfigConflict(configWritePending);
      const message = conflict ? t('settings.centerConflict') : getErrorMessage(error) || 'unknown';
      toast.error(t('settings.saveFailed', { message }));
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  }, [
    autoStartSyncFailed,
    connectionSettings,
    t,
    savedConfig,
    setSavedConfig,
    draftConfig,
    setDraftConfig,
    savedControlSettings,
    setSavedControlSettings,
    draftControlSettings,
    setDraftControlSettings,
    savedToolDrafts,
    setSavedToolDrafts,
    setDraftToolDrafts,
    draftToolDrafts,
    savedThemeMode,
    setSavedThemeMode,
    draftThemeMode,
    savedThemeStyle,
    setSavedThemeStyle,
    draftThemeStyle,
    tools,
    setThemeMode,
    setThemeStyle,
    fetchTimelineStatuses,
    loadPlugins,
    loadTools,
    requestEmbeddingPreflightConfirmation,
    formatLlmValidationIssue,
  ]);

  const handleDiscardChanges = useCallback(async () => {
    connectionSettings.discard();
    setDraftConfig(structuredClone(savedConfig));
    setDraftControlSettings(savedControlSettings ? structuredClone(savedControlSettings) : null);
    setDraftToolDrafts(structuredClone(savedToolDrafts));
    setDraftThemeMode(savedThemeMode);
    setThemeMode(savedThemeMode, { persist: true });
    setDraftThemeStyle(savedThemeStyle);
    setThemeStyle(savedThemeStyle, { persist: true });
    await previewLanguageSelection(savedConfig.preferences.language);
  }, [
    connectionSettings,
    savedConfig,
    setDraftConfig,
    savedControlSettings,
    setDraftControlSettings,
    savedToolDrafts,
    setDraftToolDrafts,
    savedThemeMode,
    setDraftThemeMode,
    setThemeMode,
    savedThemeStyle,
    setDraftThemeStyle,
    setThemeStyle,
  ]);

  return {
    saving,
    configConflict,
    handleSaveChanges,
    handleDiscardChanges,
    embeddingPreflightPrompt,
    confirmEmbeddingPreflight,
    cancelEmbeddingPreflight,
  };
}

export type { UseSettingsPersistenceReturn };
