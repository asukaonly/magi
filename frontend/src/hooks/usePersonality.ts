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
  type PersonalityConfig,
  type PersonaSummary,
} from '@/api/modules/personas';
import { errorCode } from '@/components/personality/authoring/personaCreationModel';
import { bindDisplayName, presentationSchema, readReferenceDossier, type PersonaBaseline } from '@/components/personality/authoring/personaPresentation';
import { createPersonaDraftStore, editDraftSchema } from '@/components/personality/authoring/personaDraftStore';
import type { LanguageCode } from '@/api/modules/config';
import { isPersonaConflict, persistCustomPersona, persistPersonaEdit, requirePersonaSnapshot } from '@/components/personality/authoring/persistCustomPersona';
import { useSettingsPersonaDraft, type SettingsPersonaCreation } from '@/components/personality/authoring/useSettingsPersonaDraft';
import { useDraftUndo, type DraftCheckpoint } from '@/components/personality/authoring/useDraftUndo';
import { copyPersonaDraft, otherAuthoringMode } from '@/components/personality/authoring/settingsPersonaDraft';
import { isFreeform } from '@/components/personality/authoring/freeform';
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
  baseline: PersonaBaseline | null;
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
  hasAlternate: boolean;

  // Actions
  patch: (fn: (draft: PersonalityConfig) => void) => void;
  switchAuthoringMode: () => void;
  restoreDraft: (checkpoint: DraftCheckpoint) => void;
  canUndo: boolean;
  undo: () => void;
  selectPersonality: (id: string) => void;
  startNewPersonality: () => void;
  copyPersonality: (name: string) => void;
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

const getInitials = (name: string): string => {
  const words = name.split(/[\s_-]+/).filter(Boolean);
  if (words.length === 0) return name.charAt(0).toUpperCase();
  if (words.length === 1) return words[0].charAt(0).toUpperCase();
  return (words[0].charAt(0) + words[words.length - 1].charAt(0)).toUpperCase();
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
  const baseline = useRef<PersonaBaseline | null>(null);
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
    creation, resumable: hasNewDraft, begin: beginDraft, beginCopy, pause: pauseDraft,
    discard: discardDraft, edit: editDraft,
  } = useSettingsPersonaDraft(setConfig);
  const isNewMode = creation !== null;
  const phase = creation?.draft.creation.phase;
  const generating = phase === 'resolving' || phase === 'verifying' || phase === 'generating';
  const pendingDescription = Boolean(creation?.draft.creation.description.trim());
  const missingFields = formatPersonaValidationIssues(validatePersonalityConfig(config).minimumIssues, t);
  const { remember, pop, clear: clearUndo, canUndo } = useDraftUndo(JSON.stringify([
    view.current.generation, baseline.current?.revision, creation?.draft.creation.draftId,
  ]));
  const authoredFields = creation?.draft.authoredFields;
  const copy = creation?.draft.copy;
  const alternate = creation ? creation.draft.alternate?.config : baseline.current && edits.read(selectedId)?.alternate;

  const retainEdit = useCallback((next: PersonalityConfig) => {
    const saved = baseline.current;
    if (!saved || saved.id !== view.current.id) return;
    const previous = configRef.current;
    const other = isFreeform(previous) !== isFreeform(next) ? previous : edits.read(saved.id)?.alternate;
    edits.write(saved.id, other || personaChanged(next, saved.config)
      ? { revision: saved.revision, presentation: saved.presentation, original: saved.config, config: next, alternate: other }
      : null);
  }, [edits]);

  const applyDraft = useCallback(({ config: next, authoredFields: fields }: DraftCheckpoint) => {
    if (view.current.id === '__new__') {
      if (!authoringLocale) return;
      editDraft(next, authoringLocale, fields);
    } else retainEdit(next);
    setConfig(next);
  }, [authoringLocale, editDraft, retainEdit, setConfig]);

  const restoreDraft = useCallback((checkpoint: DraftCheckpoint) => {
    if (!personaChanged(checkpoint.config, configRef.current)) return;
    remember({ config: configRef.current, authoredFields });
    applyDraft(checkpoint);
  }, [applyDraft, authoredFields, remember]);

  const switchAuthoringMode = () => {
    if (generating || loading || savePending.current || (!creation && !baseline.current)) return;
    const next = otherAuthoringMode(config, alternate ?? undefined,
      baseline.current?.presentation.is_builtin ?? Boolean(copy?.bindSubject));
    if (next) restoreDraft({ config: next });
  };

  const undo = useCallback(() => {
    const prior = pop();
    if (prior) applyDraft(prior);
  }, [applyDraft, pop]);

  const patch = useCallback((fn: (draft: PersonalityConfig) => void) => {
    const next = structuredClone(configRef.current);
    fn(next);
    if (!personaChanged(next, configRef.current)) return;
    const saved = baseline.current;
    if ((saved || copy) && next.name !== configRef.current.name) {
      // While an input is empty keep a stable binding for the next keystroke.
      const fallback = saved?.config.name ?? copy?.initialName ?? '';
      bindDisplayName(next, configRef.current.name || fallback,
        next.name || fallback, saved?.presentation.is_builtin ?? Boolean(copy?.bindSubject));
    }
    remember({ config: configRef.current, authoredFields }, next);
    applyDraft({ config: next });
  }, [applyDraft, authoredFields, copy, remember]);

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
        const snapshot = requirePersonaSnapshot(result, id);
        const { updated_at: revision, config: next } = snapshot;
        if (!isCurrent() || view.current !== selected || baseline.current !== saved || configRef.current !== draft) return;
        const local = discardDraft ? null : edits.read(id);
        if (discardDraft) {
          edits.write(id, null);
          clearUndo();
        }
        const referenceDossier = readReferenceDossier(snapshot.reference_dossier);
        baseline.current = local
          ? { id, revision: local.revision, config: local.original, presentation: local.presentation,
              referenceDossier: local.revision === revision ? referenceDossier : undefined }
          : { id, revision, config: next, presentation: presentationSchema.parse(snapshot), referenceDossier };
        setConfig(local?.config ?? next);
        setConflict(local !== null && local.revision !== revision);
        setDetailError(false);
      } catch {
        if (isCurrent() && view.current === selected && baseline.current === saved) setDetailError(true);
      } finally {
        if (isCurrent()) setLoading(false);
      }
    },
    [beginRequest, clearUndo, edits, setConfig]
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

  const copyPersonality = useCallback((name: string) => {
    const saved = baseline.current;
    if (savePending.current || !saved || saved.id !== view.current.id ||
        !name.trim() || !validatePersonalityConfig(configRef.current).isMinimumReady) return;
    if (beginCopy(copyPersonaDraft(saved, configRef.current, name.trim()))) setSelectedId('__new__');
    else toast.warning(t('personality.identity.occupied'));
  }, [beginCopy, setSelectedId, t]);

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
          referenceDossier: isFreeform(submitted) ? undefined : origin?.referenceDossier,
          locale,
          revision: source.revision,
        });
        if (!isCurrent() || view.current !== selected) return;
        const newerDraft = configRef.current !== submitted;
        const next = detail.config;
        setSelectedId(detail.persona_id);
        baseline.current = { id: detail.persona_id, revision: detail.updated_at, config: next,
          presentation: presentationSchema.parse(detail), referenceDossier: readReferenceDossier(detail.reference_dossier) };
        if (!newerDraft) setConfig(next);
        else retainEdit(configRef.current);
        discardDraft();
        toast.success(t('personality.createSuccess'));
        await loadList();
      } else {
        if (!saved) return;
        const detail = await persistPersonaEdit(
          selected.id, submitted, saved.revision, saved.presentation.locale,
        );
        if (!isCurrent() || view.current !== selected) return;
        beginRequest('detail');
        const { updated_at: revision, config: next } = detail;
        baseline.current = { id: selected.id, revision, config: next,
          presentation: presentationSchema.parse(detail), referenceDossier: readReferenceDossier(detail.reference_dossier) };
        edits.write(selected.id, null);
        if (configRef.current === submitted) setConfig(next);
        else retainEdit(configRef.current);
        setConflict(false);
        setDetailError(false);
        toast.success(t('personality.saveSuccess'));
        await loadList();
      }
    } catch (error) {
      if (!isCurrent() || view.current !== selected) return;
      if (isPersonaConflict(error)) {
        setConflict(true);
        if (creation) await loadList();
      } else if (errorCode(error) === 'PERSONA_REFERENCE_CHECK_FAILED') {
        toast.error(t('personaPreview.reference.saveBlocked', { ns: 'onboarding' }));
      } else handleError(error, 'Save personality');
    } finally {
      savePending.current = false;
      if (isCurrent()) setSaving(false);
    }
  }, [authoringLocale, beginRequest, conflict, creation, discardDraft, edits, generating, isNewMode,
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
      if (isPersonaConflict(error)) setConflict(true);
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
    baseline: baseline.current,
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
    hasAlternate: Boolean(alternate),
    switching,
    selectedInfo,
    switchPrompt,

    // Actions
    patch,
    switchAuthoringMode,
    restoreDraft,
    canUndo,
    undo,
    selectPersonality,
    startNewPersonality,
    copyPersonality,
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
  getInitials,
};
