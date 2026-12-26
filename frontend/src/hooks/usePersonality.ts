/**
 * usePersonality hook - Manages personality configuration state and operations.
 *
 * This hook encapsulates all personality-related business logic including:
 * - Loading and saving personality configurations
 * - Switching between personalities
 * - Resumable creation drafts
 * - CRUD operations
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { toast } from 'sonner';
import { useTranslation } from 'react-i18next';
import {
  personasApi,
  DEFAULT_PERSONALITY_CONFIG,
  type ClosenessGrowth,
  type PersonalityConfig,
  type PersonaSummary,
  type PersonaDetail,
  type SituationalShift,
} from '@/api/modules/personas';
import { createPersonaDraftStore, editDraftSchema } from '@/components/personality/authoring/personaDraftStore';
import type { LanguageCode } from '@/api/modules/config';
import { persistCustomPersona } from '@/components/personality/authoring/persistCustomPersona';
import { useSettingsPersonaDraft, type SettingsPersonaCreation } from '@/components/personality/authoring/useSettingsPersonaDraft';
import { handleError } from '@/utils/error-handler';
import { formatPersonaValidationIssues, validatePersonalityConfig } from '@/utils/personaValidation';

// ============================================================================
// Types
// ============================================================================

export interface PersonalityInfo {
  id: string;          // persona_id (UUID)
  name: string;        // display name
  displayName: string;
  subtitle?: string;
  avatar?: string;
}

export interface UsePersonalityOptions {
  initialPersonalityId?: string;
  authoringLocale?: LanguageCode;
}

export interface UsePersonalityReturn {
  // State
  config: PersonalityConfig;
  list: PersonalityInfo[];
  currentId: string;
  selectedId: string;
  isNewMode: boolean;
  loading: boolean;
  loadError: boolean;
  retrying: boolean;
  detailReady: boolean;
  canSavePersona: boolean;
  missingFields: string[];
  saving: boolean;
  conflict: boolean;
  generating: boolean;
  switching: boolean;
  selectedInfo: PersonalityInfo | undefined;
  switchPrompt: {
    phrase: string;
    fromName: string;
    toName: string;
    targetId: string;
  } | null;

  creation: SettingsPersonaCreation | null;
  hasNewDraft: boolean;

  // Actions
  patch: (fn: (draft: PersonalityConfig) => void) => void;
  selectPersonality: (id: string) => void;
  startNewPersonality: () => void;
  cancelNewPersonality: () => void;
  save: () => Promise<void>;
  switchPersonality: () => Promise<void>;
  confirmSwitchPersonality: () => Promise<void>;
  cancelSwitchPersonality: () => void;
  deletePersonality: () => Promise<void>;
  deleteConfirmOpen: boolean;
  requestDeletePersonality: () => void;
  confirmDeletePersonality: () => Promise<void>;
  cancelDeletePersonality: () => void;
  reload: () => Promise<void>;
  retryLoad: () => Promise<void>;
}

// ============================================================================
// Constants
// ============================================================================

const CONFIDENCE_OPTIONS = ['Extremely High', 'High', 'Medium', 'Low'] as const;

// ============================================================================
// Helper Functions
// ============================================================================

const normalizeSituationalShift = (item: Partial<SituationalShift> = {}): SituationalShift => ({
  when: item.when || '',
  shift: item.shift || '',
  serious_clamp: Boolean(item.serious_clamp),
});

const normalizeClosenessGrowth = (item?: Partial<ClosenessGrowth>): ClosenessGrowth => ({
  familiar: item?.familiar || '',
  close: item?.close || '',
  turning_point: item?.turning_point || '',
});

const mergeConfig = (incoming: Partial<PersonalityConfig>): PersonalityConfig => {
  const next = structuredClone(DEFAULT_PERSONALITY_CONFIG);
  next.name = incoming.name || next.name;
  next.avatar = incoming.avatar || next.avatar;
  next.description = incoming.description || next.description;
  next.appearance_prompt = incoming.appearance_prompt || next.appearance_prompt;
  next.identity_core = { ...next.identity_core, ...(incoming.identity_core || {}) };
  next.idiolect = { ...next.idiolect, ...(incoming.idiolect || {}) };
  next.registers = { ...next.registers, ...(incoming.registers || {}) };
  next.situational_shifts = Array.isArray(incoming.situational_shifts)
    ? incoming.situational_shifts.map(normalizeSituationalShift)
    : next.situational_shifts;
  next.closeness_growth = normalizeClosenessGrowth(incoming.closeness_growth);
  next.interim_lines = incoming.interim_lines ?? next.interim_lines;
  next.bootstrap = incoming.bootstrap ?? next.bootstrap;
  return next;
};

const parseLines = (value: string): string[] =>
  value
    .split('\n')
    .map((item) => item.trim())
    .filter(Boolean);

const toLines = (items: string[]): string => items.join('\n');

const getInitials = (name: string): string => {
  const words = name.split(/[\s_-]+/).filter(Boolean);
  if (words.length === 0) return name.charAt(0).toUpperCase();
  if (words.length === 1) return words[0].charAt(0).toUpperCase();
  return (words[0].charAt(0) + words[words.length - 1].charAt(0)).toUpperCase();
};

const requirePersonaSnapshot = (detail: PersonaDetail | null | undefined, id?: string): PersonaDetail => {
  if (!detail || (id && detail.persona_id !== id) || !Number.isFinite(detail.updated_at) || detail.updated_at < 0) {
    throw new Error('Invalid persona snapshot');
  }
  return detail;
};

// ============================================================================
// Hook Implementation
// ============================================================================

function personaChanged(draft: PersonalityConfig, saved: PersonalityConfig) {
  return draft !== saved && JSON.stringify(draft) !== JSON.stringify(saved);
}

export function usePersonality(
  options: UsePersonalityOptions = {}
): UsePersonalityReturn {
  const { initialPersonalityId, authoringLocale } = options;
  const { t } = useTranslation('app');
  const beginRequest = useRequestOwner();
  const view = useRef({ id: initialPersonalityId || '', generation: 0 });
  const baseline = useRef<{ id: string; revision: number; config: PersonalityConfig } | null>(null);
  const [edits] = useState(() => createPersonaDraftStore(editDraftSchema, 'edit'));
  const savePending = useRef(false);
  const [conflict, setConflict] = useState(false);

  // Loading states
  const [loading, setLoading] = useState(false);
  const [listLoading, setListLoading] = useState(false);
  const [activeLoading, setActiveLoading] = useState(false);
  const [listError, setListError] = useState(false);
  const [activeError, setActiveError] = useState(false);
  const [detailError, setDetailError] = useState(false);
  const [saving, setSaving] = useState(false);
  const [switching, setSwitching] = useState(false);

  // Personality state – identity is now UUID-based
  const [currentId, setCurrentId] = useState('');
  const [selectedId, setSelectedIdState] = useState(initialPersonalityId || '');
  const setSelectedId = useCallback((id: string) => {
    view.current = { id, generation: view.current.generation + 1 };
    baseline.current = null;
    beginRequest('detail');
    setSelectedIdState(id);
    setLoading(false);
    setDetailError(false);
    setConflict(false);
  }, [beginRequest]);
  const [config, setConfigState] = useState<PersonalityConfig>(DEFAULT_PERSONALITY_CONFIG);
  const configRef = useRef(config);
  const setConfig = useCallback((next: PersonalityConfig) => {
    configRef.current = next;
    setConfigState(next);
  }, []);
  const [list, setList] = useState<PersonalityInfo[]>([]);

  // Form state
  const [switchPrompt, setSwitchPrompt] = useState<{
    phrase: string;
    fromName: string;
    toName: string;
    targetId: string;
  } | null>(null);

  // ============================================================================
  // Patch Function
  // ============================================================================

  const {
    creation, resumable: hasNewDraft, begin: beginDraft, pause: pauseDraft,
    discard: discardDraft, edit: editDraft,
  } = useSettingsPersonaDraft(setConfig);
  const isNewMode = creation !== null;
  const phase = creation?.draft.creation.phase;
  const generating = phase === 'resolving' || phase === 'verifying' || phase === 'generating';
  const pendingDescription = Boolean(creation?.draft.creation.description.trim());
  const missingFields = isNewMode
    ? formatPersonaValidationIssues(validatePersonalityConfig(config).minimumIssues, t)
    : [];

  const retainEdit = useCallback((next: PersonalityConfig) => {
    const saved = baseline.current;
    if (!saved || saved.id !== view.current.id) return;
    edits.write(saved.id, personaChanged(next, saved.config)
      ? { revision: saved.revision, original: saved.config, config: next }
      : null);
  }, [edits]);

  const patch = useCallback((fn: (draft: PersonalityConfig) => void) => {
    const next = structuredClone(configRef.current);
    fn(next);
    if (view.current.id === '__new__') {
      if (!authoringLocale) return;
      editDraft(next, authoringLocale);
    } else {
      retainEdit(next);
    }
    setConfig(next);
  }, [authoringLocale, editDraft, retainEdit, setConfig]);

  // ============================================================================
  // Data Loading (registry-backed)
  // ============================================================================

  const loadList = useCallback(async () => {
    const isCurrent = beginRequest('list');
    setListLoading(true);
    try {
      const result = await personasApi.list();
      const summaries: PersonaSummary[] = result.data || [];
      const items: PersonalityInfo[] = summaries.map((s) => ({
        id: s.persona_id,
        name: s.name,
        displayName: s.name,
        subtitle: s.description || '',
        avatar: s.avatar_path || '',
      }));
      if (isCurrent()) { setList(items); setListError(false); }
    } catch {
      if (isCurrent()) setListError(true);
    } finally {
      if (isCurrent()) setListLoading(false);
    }
  }, [beginRequest]);

  const loadCurrent = useCallback(async (): Promise<string> => {
    const isCurrent = beginRequest('active');
    setActiveLoading(true);
    try {
      const result = await personasApi.getActive();
      const activeId = result.persona_id ?? '';
      if (!isCurrent()) return '';
      setCurrentId(activeId);
      setActiveError(false);
      return activeId;
    } catch {
      if (isCurrent()) setActiveError(true);
      return '';
    } finally {
      if (isCurrent()) setActiveLoading(false);
    }
  }, [beginRequest]);

  const loadOne = useCallback(
    async (id: string, silent = false, discardDraft = false) => {
      if (!id) return;
      const selected = view.current;
      if (selected.id !== id) return;
      const saved = baseline.current;
      const draft = configRef.current;
      if (silent && ((saved && personaChanged(draft, saved.config)) || savePending.current)) return;
      const isCurrent = beginRequest('detail');
      if (!silent || !saved) setLoading(true);
      try {
        const result = await personasApi.get(id);
        const detail = requirePersonaSnapshot(result.data, id);
        if (!isCurrent() || view.current !== selected || baseline.current !== saved || configRef.current !== draft) return;
        const next = mergeConfig(detail.config as Partial<PersonalityConfig>);
        const local = discardDraft ? null : edits.read(id);
        if (discardDraft) edits.write(id, null);
        baseline.current = local
          ? { id, revision: local.revision, config: local.original }
          : { id, revision: detail.updated_at, config: next };
        setConfig(local?.config ?? next);
        setConflict(local !== null && local.revision !== detail.updated_at);
        setDetailError(false);
      } catch {
        if (isCurrent() && view.current === selected && baseline.current === saved) setDetailError(true);
      } finally {
        if (isCurrent()) setLoading(false);
      }
    },
    [beginRequest, edits, setConfig]
  );

  const retryLoad = useCallback(async () => {
    const isCurrent = beginRequest('page');
    const selected = view.current;
    const [activeId] = await Promise.all([
      loadCurrent(),
      loadList(),
      selected.id && selected.id !== '__new__' ? loadOne(selected.id, true) : Promise.resolve(),
    ]);
    if (!isCurrent() || view.current !== selected) return;
    if (!selected.id && activeId) {
      setSelectedId(activeId);
      // Retrying a read must not discard unsaved edits or a new-persona draft.
      await loadOne(activeId, true);
    }
  }, [beginRequest, loadCurrent, loadList, loadOne, setSelectedId]);

  useEffect(() => { void retryLoad(); }, [retryLoad]);
  useCenterRefresh(retryLoad, ['personality', 'personas', 'config']);

  // ============================================================================
  // Actions
  // ============================================================================

  const selectPersonality = useCallback(
    (id: string) => {
      if (savePending.current) return;
      if (view.current.id === id) {
        void loadOne(id, true);
        return;
      }
      pauseDraft();
      setSelectedId(id);
      void loadOne(id);
    },
    [loadOne, pauseDraft, setSelectedId]
  );

  const startNewPersonality = useCallback(() => {
    if (savePending.current || view.current.id === '__new__') return;
    setSelectedId('__new__');
    beginDraft();
  }, [beginDraft, setSelectedId]);

  const cancelNewPersonality = useCallback(() => {
    if (savePending.current) return;
    discardDraft();
    setSelectedId(currentId);
    void loadOne(currentId);
  }, [currentId, discardDraft, loadOne, setSelectedId]);

  const selectedInfo = useMemo(
    () => list.find((item) => item.id === selectedId),
    [list, selectedId]
  );

  const save = useCallback(async () => {
    if (savePending.current || loading || conflict || generating || pendingDescription) return;
    const selected = view.current;
    const submitted = configRef.current;
    const saved = baseline.current;
    if (!isNewMode && (!saved || saved.id !== selected.id || !personaChanged(submitted, saved.config))) return;
    const validation = validatePersonalityConfig(submitted);
    if (!validation.isMinimumReady) {
      toast.warning(t('personality.validation.missing', {
        fields: formatPersonaValidationIssues(validation.minimumIssues, t).join(', '),
      }));
      return;
    }

    savePending.current = true;
    setSaving(true);
    const isCurrent = beginRequest('save');
    try {
      if (creation) {
        const { creation: source, origin } = creation.draft;
        const locale = source.authoringLocale ?? authoringLocale;
        if (!locale) throw new Error('Authoring language unavailable');
        const detail = await persistCustomPersona({
          personaId: source.personaId,
          config: submitted,
          referenceDossier: origin?.referenceDossier,
          locale,
          revision: source.revision,
        });
        if (!isCurrent() || view.current !== selected) return;
        const newerDraft = configRef.current !== submitted;
        const next = mergeConfig(detail.config as Partial<PersonalityConfig>);
        setSelectedId(detail.persona_id);
        baseline.current = { id: detail.persona_id, revision: detail.updated_at, config: next };
        if (!newerDraft) setConfig(next);
        else retainEdit(configRef.current);
        discardDraft();
        toast.success(t('personality.createSuccess'));
        await loadList();
      } else {
        const result = await personasApi.update(selected.id, {
          expected_updated_at: saved!.revision,
          name: submitted.name,
          config_json: JSON.stringify(submitted),
        });
        const detail = requirePersonaSnapshot(result.data, selected.id);
        if (!isCurrent() || view.current !== selected) return;
        beginRequest('detail');
        const next = mergeConfig(detail.config as Partial<PersonalityConfig>);
        baseline.current = { id: selected.id, revision: detail.updated_at, config: next };
        if (configRef.current === submitted) setConfig(next);
        retainEdit(configRef.current);
        setConflict(false);
        setDetailError(false);
        toast.success(t('personality.saveSuccess'));
        await loadList();
      }
    } catch (error) {
      if (!isCurrent() || view.current !== selected) return;
      if (typeof error === 'object' && error !== null && 'status' in error && (error.status === 409 || error.status === 428)) {
        setConflict(true);
      } else handleError(error, 'Save personality');
    } finally {
      savePending.current = false;
      if (isCurrent()) setSaving(false);
    }
  }, [authoringLocale, beginRequest, conflict, creation, discardDraft, generating, isNewMode,
    loadList, loading, pendingDescription, retainEdit, setConfig, setSelectedId, t]);

  const switchPersonality = useCallback(async () => {
    if (selectedId === currentId) {
      return;
    }

    setSwitching(true);
    try {
      const retentionPhrase = t('personality.switchPromptFallback');
      const currentInfo = list.find((item) => item.id === currentId);
      setSwitchPrompt({
        phrase: retentionPhrase,
        fromName: currentInfo?.displayName || '',
        toName: selectedInfo?.displayName || '',
        targetId: selectedId,
      });
    } finally {
      setSwitching(false);
    }
  }, [currentId, selectedId, selectedInfo?.displayName, list, t]);

  const confirmSwitchPersonality = useCallback(async () => {
    if (!switchPrompt) {
      return;
    }

    setSwitching(true);
    const isCurrent = beginRequest('switch');
    try {
      await personasApi.setActive(switchPrompt.targetId);
      if (!isCurrent()) return;
      beginRequest('active');
      setCurrentId(switchPrompt.targetId);
      setSwitchPrompt(null);
      toast.success(t('personality.switchSuccess', { name: switchPrompt.toName }));
    } catch (error) {
      if (isCurrent()) handleError(error, 'Switch personality');
    } finally {
      if (isCurrent()) setSwitching(false);
    }
  }, [switchPrompt, t, beginRequest]);

  const cancelSwitchPersonality = useCallback(() => {
    setSwitchPrompt(null);
  }, []);

  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false);
  const deleteTarget = useRef<{ id: string; revision: number } | null>(null);

  const requestDeletePersonality = useCallback(() => {
    if (!selectedId || selectedId === currentId || !baseline.current || savePending.current) return;
    deleteTarget.current = { id: selectedId, revision: baseline.current.revision };
    setDeleteConfirmOpen(true);
  }, [selectedId, currentId]);

  const confirmDeletePersonality = useCallback(async () => {
    setDeleteConfirmOpen(false);
    const target = deleteTarget.current;
    deleteTarget.current = null;
    if (!target) return;
    const selected = view.current;
    const isCurrent = beginRequest('delete');
    try {
      await personasApi.delete(target.id, target.revision);
      edits.write(target.id, null);
      if (!isCurrent()) return;
      await loadList();
      const activeId = await loadCurrent();
      if (isCurrent() && view.current === selected && selected.id === target.id) {
        setSelectedId(activeId);
        await loadOne(activeId);
      }
    } catch (error) {
      if (!isCurrent() || view.current !== selected) return;
      if (typeof error === 'object' && error !== null && 'status' in error && (error.status === 409 || error.status === 428)) setConflict(true);
      else handleError(error, 'Delete personality');
    }
  }, [edits, loadList, loadCurrent, loadOne, beginRequest, setSelectedId]);

  const cancelDeletePersonality = useCallback(() => {
    setDeleteConfirmOpen(false);
  }, []);

  const deletePersonality = confirmDeletePersonality;

  const reload = useCallback(async () => {
    await loadOne(selectedId, false, true);
  }, [loadOne, selectedId]);

  // ============================================================================
  // Computed Values
  // ============================================================================

  return {
    // State
    config,
    list,
    currentId,
    selectedId,
    isNewMode,
    loading,
    loadError: listError || activeError || detailError,
    retrying: loading || listLoading || activeLoading,
    detailReady: isNewMode || baseline.current?.id === selectedId,
    missingFields,
    canSavePersona: isNewMode
      ? !missingFields.length && !pendingDescription && !generating && Boolean(authoringLocale)
      : baseline.current?.id === selectedId && personaChanged(config, baseline.current.config),
    saving,
    conflict,
    generating,
    creation,
    hasNewDraft,
    switching,
    selectedInfo,
    switchPrompt,

    // Actions
    patch,
    selectPersonality,
    startNewPersonality,
    cancelNewPersonality,
    save,
    switchPersonality,
    confirmSwitchPersonality,
    cancelSwitchPersonality,
    deletePersonality,
    deleteConfirmOpen,
    requestDeletePersonality,
    confirmDeletePersonality,
    cancelDeletePersonality,
    reload,
    retryLoad,
  };
}

// ============================================================================
// Export Utilities
// ============================================================================

export {
  CONFIDENCE_OPTIONS,
  parseLines,
  toLines,
  getInitials,
  normalizeSituationalShift,
  normalizeClosenessGrowth,
  mergeConfig,
};
