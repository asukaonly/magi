import { getCachedSystemConfig } from '@/runtime/config-read-cache';
import { useConnectionSettings, type ConnectionSettingsController } from './useConnectionSettings';
/**
 * Settings page state management hook.
 *
 * Manages all configuration, plugins, tools, and timeline state with
 * a saved/draft pattern for dirty tracking and save/discard operations.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { type SystemConfig } from '@/api/modules/config';
import { type ControlSettingsDTO } from '@/api/modules/control';
import { type PluginPackageState, type PluginRegistryEntry } from '@/api/modules/plugins';
import { type ToolConfig } from '@/api/modules/tools';
import { type SourceStatusItem } from '@/api/modules/sources';
import { useThemeStore, type ThemeMode, type ThemeStyle } from '@/stores/theme';
import { useDesktopPreferencesStore } from '@/stores/desktop-preferences';
import type {
  MemoryToggleFieldId,
  SettingsPageHandle,
  ToolDraftMap,
  SettingsConflictTarget,
} from '@/types/settings';
import { serialize } from '@/utils/settings-helpers';
import { useSettingsConfig } from './useSettingsConfig';
import { useSettingsNavigation } from './useSettingsNavigation';
import { useSettingsPersistence, type EmbeddingPreflightPrompt } from './useSettingsPersistence';
import { useSettingsPluginsTimeline } from './useSettingsPluginsTimeline';
import { useSettingsTools } from './useSettingsTools';

// ============================================================================
// Hook Return Type
// ============================================================================

export interface UseSettingsReturn {
  connectionSettings: ConnectionSettingsController;
  // Loading states
  loading: boolean;
  configError: string | null;
  fetchConfig: (options?: { silent?: boolean; discardDraft?: boolean }) => Promise<void>;
  saving: boolean;
  configConflict: SettingsConflictTarget | null;
  reloadConflictedSettings: () => Promise<void>;
  autoStartSyncFailed: boolean;

  // Navigation
  activeSection: string;
  setActiveSection: (section: string) => void;
  expandedGroups: Record<string, boolean>;
  getGroupExpanded: (groupId: string) => boolean;
  setGroupExpanded: (groupId: string, expanded: boolean) => void;
  handleNavItemClick: (itemId: string, isGroup: boolean, firstChildId?: string) => void;

  // Section helpers
  usesInnerPaneScroll: boolean;

  // Config state (saved/draft)
  savedConfig: SystemConfig;
  draftConfig: SystemConfig;
  patchDraftConfig: (updater: (draft: SystemConfig) => void) => void;
  syncNormalizedLlmConfig: (nextLlmConfig: SystemConfig['llm']) => void;
  draftControlSettings: ControlSettingsDTO | null;
  patchDraftControlSettings: (updater: (draft: ControlSettingsDTO) => void) => void;

  // Theme state (saved/draft)
  draftThemeMode: ThemeMode;
  handleThemePreviewChange: (mode: ThemeMode) => void;
  draftThemeStyle: ThemeStyle;
  handleThemeStylePreviewChange: (style: ThemeStyle) => void;

  // Language
  handleLanguageDraftChange: (value: string) => void;

  updateMemoryToggle: (field: MemoryToggleFieldId, checked: boolean) => void;

  // Plugins
  pluginsError: string | null;
  timelineStatusesError: string | null;
  pluginRegistryError: string | null;
  plugins: PluginPackageState[];
  pluginsLoading: boolean;
  pluginRegistryEntries: PluginRegistryEntry[];
  pluginRegistryFingerprint: string | null;
  pluginRegistryLoading: boolean;
  pluginProcessingIds: Record<string, string>;
  handlePluginAction: (pluginId: string, action: 'reload') => Promise<void>;
  loadPlugins: (options?: { silent?: boolean }) => Promise<void>;
  loadPluginRegistry: (options?: { silent?: boolean; force?: boolean }) => Promise<void>;
  loadPluginsAndSources: () => Promise<void>;

  // Tools
  tools: ToolConfig[];
  toolsLoading: boolean;
  toolsError: string | null;
  draftToolDrafts: ToolDraftMap;
  handleToolDraftChange: (toolName: string, path: string, value: unknown) => void;
  handleToolEnabledChange: (toolName: string, enabled: boolean) => void;

  // Timeline
  timelineStatuses: SourceStatusItem[];
  timelineStatusesLoading: boolean;
  fetchTimelineStatuses: () => Promise<void>;

  // Contribution sub-nav selections
  channelsSelection: string | null;
  setChannelsSelection: React.Dispatch<React.SetStateAction<string | null>>;

  // Dirty tracking
  dirty: boolean;

  // Actions
  handleSaveChanges: () => Promise<void>;
  handleDiscardChanges: () => Promise<void>;
  embeddingPreflightPrompt: EmbeddingPreflightPrompt | null;
  confirmEmbeddingPreflight: () => void;
  cancelEmbeddingPreflight: () => void;

  // Ref handle getter
  getHandle: () => SettingsPageHandle;
}

// ============================================================================
// Hook Implementation
// ============================================================================

export function useSettings(): UseSettingsReturn {
  const connectionSettings = useConnectionSettings();
  const autoStartSyncFailed = useDesktopPreferencesStore(state => state.autoStartSyncFailed);
  const themeMode = useThemeStore((state) => state.mode);
  const setThemeMode = useThemeStore((state) => state.setMode);
  const themeStyle = useThemeStore((state) => state.style);
  const setThemeStyle = useThemeStore((state) => state.setStyle);

  // ========================================
  // State Declarations
  // ========================================

  // Theme state (saved/draft)
  const [savedThemeMode, setSavedThemeMode] = useState<ThemeMode>(themeMode);
  const [draftThemeMode, setDraftThemeMode] = useState<ThemeMode>(themeMode);
  const [savedThemeStyle, setSavedThemeStyle] = useState<ThemeStyle>(themeStyle);
  const [draftThemeStyle, setDraftThemeStyle] = useState<ThemeStyle>(themeStyle);

  const {
    loading,
    configError,
    savedConfig,
    setSavedConfig,
    draftConfig,
    setDraftConfig,
    savedControlSettings,
    setSavedControlSettings,
    draftControlSettings,
    setDraftControlSettings,
    patchDraftConfig,
    syncNormalizedLlmConfig,
    patchDraftControlSettings,
    fetchConfig,
    loadControlSettings,
    handleLanguageDraftChange,
    updateMemoryToggle,
  } = useSettingsConfig({
    themeMode,
    setSavedThemeMode,
    setDraftThemeMode,
    themeStyle,
    setSavedThemeStyle,
    setDraftThemeStyle,
  });

  const {
    activeSection,
    setActiveSection,
    expandedGroups,
    getGroupExpanded,
    setGroupExpanded,
    handleNavItemClick,
    usesInnerPaneScroll,
    channelsSelection,
    setChannelsSelection,
  } = useSettingsNavigation();
  const {
    plugins,
    pluginsLoading,
    pluginsError, timelineStatusesError, pluginRegistryError,
    pluginRegistryEntries,
    pluginRegistryFingerprint,
    pluginRegistryLoading,
    pluginProcessingIds,
    handlePluginAction,
    loadPlugins,
    loadPluginRegistry,
    loadPluginsAndSources,
    timelineStatuses,
    timelineStatusesLoading,
    fetchTimelineStatuses,
  } = useSettingsPluginsTimeline(activeSection);
  const {
    tools,
    toolsLoading,
    toolsError,
    savedToolDrafts,
    setSavedToolDrafts,
    draftToolDrafts,
    setDraftToolDrafts,
    loadTools,
    handleToolDraftChange,
    handleToolEnabledChange,
  } = useSettingsTools();

  const {
    saving,
    configConflict,
    handleSaveChanges,
    handleDiscardChanges,
    embeddingPreflightPrompt,
    confirmEmbeddingPreflight,
    cancelEmbeddingPreflight,
  } = useSettingsPersistence({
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
  });

  // ========================================
  // Effects
  // ========================================

  // Own the mount snapshot without preventing a new effect lifetime from loading.
  const [initialLoaders] = useState(() => [
    () => fetchConfig({ silent: !!getCachedSystemConfig() }), loadControlSettings, loadTools,
  ]);
  useEffect(() => {
    void Promise.all(initialLoaders.map(load => load()));
  }, [initialLoaders]);

  // ========================================
  // Dirty Tracking
  // ========================================

  const savedConfigJson = useMemo(() => serialize(savedConfig), [savedConfig]);
  const savedControlJson = useMemo(() => serialize(savedControlSettings), [savedControlSettings]);
  const savedToolsJson = useMemo(() => serialize(savedToolDrafts), [savedToolDrafts]);
  const configDirty = useMemo(() => savedConfig !== draftConfig && savedConfigJson !== serialize(draftConfig), [savedConfig, draftConfig, savedConfigJson]);
  const controlDirty = useMemo(() => savedControlSettings !== draftControlSettings && savedControlJson !== serialize(draftControlSettings), [savedControlSettings, draftControlSettings, savedControlJson]);
  const toolsDirty = useMemo(() => savedToolDrafts !== draftToolDrafts && savedToolsJson !== serialize(draftToolDrafts), [savedToolDrafts, draftToolDrafts, savedToolsJson]);
  const dirty = configDirty || controlDirty || toolsDirty || savedThemeMode !== draftThemeMode || savedThemeStyle !== draftThemeStyle || connectionSettings.dirty;

  // ========================================
  // Event Handlers
  // ========================================

  const handleThemePreviewChange = useCallback((mode: ThemeMode) => {
    setDraftThemeMode(mode);
    setThemeMode(mode, { persist: false });
  }, [setThemeMode]);

  const handleThemeStylePreviewChange = useCallback((style: ThemeStyle) => {
    setDraftThemeStyle(style);
    setThemeStyle(style, { persist: false });
  }, [setThemeStyle]);

  // ========================================
  // Ref Handle
  // ========================================

  const handleRef = useRef<SettingsPageHandle>({
    isSaving: () => saving,
    hasUnsavedChanges: () => dirty,
    discardChanges: handleDiscardChanges,
  });

  // Update ref when dependencies change
  handleRef.current.isSaving = () => saving;
  handleRef.current.hasUnsavedChanges = () => dirty;
  handleRef.current.discardChanges = handleDiscardChanges;

  const getHandle = useCallback((): SettingsPageHandle => handleRef.current, []);

  // ========================================
  // Return
  // ========================================

  const reloadConflictedSettings = useCallback(async () => {
    if (configConflict === 'control') await loadControlSettings({ silent: true, discardDraft: true });
    else if (configConflict === 'config') await fetchConfig({ silent: true, discardDraft: true });
    else if (configConflict?.startsWith('tool:')) await loadTools({ silent: true, discardTool: configConflict.slice(5) });
  }, [configConflict, loadControlSettings, fetchConfig, loadTools]);

  return {
    connectionSettings,
    // Loading states
    loading,
    configError,
    fetchConfig,
    saving,
    configConflict,
    reloadConflictedSettings,
    autoStartSyncFailed,

    // Navigation
    activeSection,
    setActiveSection,
    expandedGroups,
    getGroupExpanded,
    setGroupExpanded,
    handleNavItemClick,

    // Section helpers
    usesInnerPaneScroll,

    // Config state
    savedConfig,
    draftConfig,
    patchDraftConfig,
    syncNormalizedLlmConfig,
    draftControlSettings,
    patchDraftControlSettings,

    // Theme state
    draftThemeMode,
    handleThemePreviewChange,
    draftThemeStyle,
    handleThemeStylePreviewChange,

    // Language
    handleLanguageDraftChange,

    // Memory
    updateMemoryToggle,

    // Plugins
    plugins,
    pluginsLoading,
    pluginsError, timelineStatusesError, pluginRegistryError,
    pluginRegistryEntries,
    pluginRegistryFingerprint,
    pluginRegistryLoading,
    pluginProcessingIds,
    handlePluginAction,
    loadPlugins,
    loadPluginRegistry,
    loadPluginsAndSources,

    // Tools
    tools,
    toolsLoading,
    toolsError,
    draftToolDrafts,
    handleToolDraftChange,
    handleToolEnabledChange,

    // Timeline
    timelineStatuses,
    timelineStatusesLoading,
    fetchTimelineStatuses,

    // Contribution sub-nav selections
    channelsSelection,
    setChannelsSelection,

    // Dirty tracking
    dirty,

    // Actions
    handleSaveChanges,
    handleDiscardChanges,
    embeddingPreflightPrompt,
    confirmEmbeddingPreflight,
    cancelEmbeddingPreflight,

    // Ref handle
    getHandle,
  };
}
