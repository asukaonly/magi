import { useCallback, useRef, useState } from 'react';
import type { LanguageCode } from '@/api/modules/config';
import type { PersonalityConfig } from '@/api/modules/personas';
import type { GeneratedPersonaDraft, PersonaCreationDraft } from './personaCreationModel';
import { createPersonaDraftStore } from './personaDraftStore';
import { isFreeform } from './freeform';
import {
  applySettingsGeneration, editSettingsPersona, newSettingsPersonaDraft, resetSettingsDescription,
  settingsPersonaDraftSchema, type SettingsPersonaDraft,
} from './settingsPersonaDraft';

export interface SettingsPersonaCreation {
  draft: SettingsPersonaDraft;
  onCreationDraftChange: (next: PersonaCreationDraft | null) => void;
  onGenerated: (result: GeneratedPersonaDraft) => void;
  clearDescription: () => void;
}

/** Own a single resumable new-persona form in this center's settings session. */
export function useSettingsPersonaDraft(applyForm: (config: PersonalityConfig) => void) {
  const [store] = useState(() => createPersonaDraftStore(settingsPersonaDraftSchema, 'new'));
  const [draft, setDraft] = useState<SettingsPersonaDraft | null>(null);
  const active = useRef<SettingsPersonaDraft | null>(null);
  const [resumable, setResumable] = useState(() => store.read('current') !== null);

  const publish = useCallback((next: SettingsPersonaDraft | null) => {
    active.current = next;
    setDraft(next);
    store.write('current', next);
    setResumable(next !== null);
  }, [store]);

  const begin = useCallback(() => {
    const next = store.read('current') ?? newSettingsPersonaDraft();
    publish(next);
    applyForm(next.config);
  }, [applyForm, publish, store]);

  const beginCopy = useCallback((next: SettingsPersonaDraft) => {
    if (active.current || store.read('current')) return false;
    publish(next);
    applyForm(next.config);
    return true;
  }, [applyForm, publish, store]);

  const pause = useCallback(() => {
    active.current = null;
    setDraft(null);
  }, []);
  const discard = useCallback(() => publish(null), [publish]);

  const edit = useCallback((config: PersonalityConfig, locale: LanguageCode, restoredFields?: string[]) => {
    const current = active.current;
    if (!current) return;
    publish(editSettingsPersona(current, config, locale, restoredFields));
  }, [publish]);

  const id = draft?.creation.draftId;
  const onCreationDraftChange = useCallback((next: PersonaCreationDraft | null) => {
    const current = active.current;
    if (!current || isFreeform(current.config) || id !== current.creation.draftId ||
        !next || next.personaId !== current.creation.personaId) return;
    publish({
      ...current,
      creation: { ...next, authoringLocale: current.creation.authoringLocale ?? next.authoringLocale },
    });
  }, [id, publish]);

  const onGenerated = useCallback((result: GeneratedPersonaDraft) => {
    const current = active.current;
    if (!current || isFreeform(current.config) || id !== current.creation.draftId) return;
    const next = applySettingsGeneration(current, result);
    publish(next);
    applyForm(next.config);
  }, [applyForm, id, publish]);

  const clearDescription = useCallback(() => {
    if (active.current) publish(resetSettingsDescription(active.current));
  }, [publish]);

  const creation: SettingsPersonaCreation | null = draft
    ? { draft, onCreationDraftChange, onGenerated, clearDescription }
    : null;
  return { creation, resumable, begin, beginCopy, pause, discard, edit };
}
