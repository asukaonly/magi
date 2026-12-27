import { z } from 'zod';
import { DEFAULT_PERSONALITY_CONFIG, personalityConfigSchema, type PersonalityConfig } from '@/api/modules/personas';
import type { LanguageCode } from '@/api/modules/config';
import { isRecord } from '@/utils/value-guards';
import { createFreeformPersona, isFreeform } from './freeform';
import { bindDisplayName, type PersonaBaseline } from './personaPresentation';
import {
  createEmptyCreationDraft, creationDraftSchema, customPersonaDraftSchema,
  type GeneratedPersonaDraft,
} from './personaCreationModel';

const blank = { ...DEFAULT_PERSONALITY_CONFIG, name: '' };

const authoringFormSchema = z.object({
  creation: creationDraftSchema,
  config: personalityConfigSchema,
  authoredFields: z.array(z.string()),
  origin: customPersonaDraftSchema.pick({
    originalDescription: true, intent: true, referenceDossier: true,
  }).optional(),
});

export const settingsPersonaDraftSchema = authoringFormSchema.extend({
  alternate: authoringFormSchema.optional(),
  copy: z.object({ originalName: z.string(), initialName: z.string(), bindSubject: z.boolean() }).optional(),
}).refine(({ alternate, config, creation }) => !alternate ||
  (creation.personaId === alternate.creation.personaId && isFreeform(config) !== isFreeform(alternate.config)));

export type SettingsPersonaDraft = z.infer<typeof settingsPersonaDraftSchema>;

export function newSettingsPersonaDraft(): SettingsPersonaDraft {
  return { creation: createEmptyCreationDraft(), config: structuredClone(blank), authoredFields: [] };
}

/** Start a separate person from visible authored fields only. No source key, relationship or evidence. */
export function copyPersonaDraft(baseline: PersonaBaseline, source: PersonalityConfig, name: string): SettingsPersonaDraft {
  const config = structuredClone(source);
  const bindSubject = baseline.presentation.is_builtin;
  bindDisplayName(config, config.name, name, bindSubject);
  config.name = name;
  return {
    creation: { ...createEmptyCreationDraft(), authoringLocale: baseline.presentation.locale },
    config, authoredFields: [], copy: { originalName: source.name, initialName: name, bindSubject },
  };
}

/** Share the visible profile, never infer structured behavior from a prompt. */
export function otherAuthoringMode(
  current: PersonalityConfig, alternate: PersonalityConfig | undefined, bindSubject: boolean,
): PersonalityConfig | undefined {
  if (!isFreeform(current)) {
    const text = alternate && isFreeform(alternate) ? alternate.identity_core.identity_statement : '';
    return createFreeformPersona(current.name, text, current);
  }
  if (!alternate || isFreeform(alternate)) return undefined;
  const restored = structuredClone(alternate);
  if (current.name) bindDisplayName(restored, restored.name, current.name, bindSubject);
  return { ...restored, name: current.name, description: current.description, avatar: current.avatar,
    appearance_prompt: current.appearance_prompt };
}

// Lists are edited as one field. Editing one register must leave its siblings generatable.
function markChanges(
  previous: unknown, next: unknown, empty: unknown, fields: Set<string>, path = '',
): void {
  if (isRecord(previous) && isRecord(next)) {
    for (const [key, value] of Object.entries(next)) {
      markChanges(previous[key], value, isRecord(empty) ? empty[key] : undefined, fields, path + '/' + key);
    }
  } else if (JSON.stringify(previous) !== JSON.stringify(next)) {
    if (JSON.stringify(empty) === JSON.stringify(next)) fields.delete(path);
    else fields.add(path);
  }
}

function overlay(
  target: unknown, authored: unknown, fields: ReadonlySet<string>, path = '',
): unknown {
  if (fields.has(path)) return authored;
  if (!isRecord(authored) || !isRecord(target)) return target;
  const updates = Object.entries(authored).map(([key, value]) =>
    [key, overlay(target[key], value, fields, path + '/' + key)] as const,
  ).filter(([, value]) => value !== undefined);
  return { ...target, ...Object.fromEntries(updates) };
}

export function editSettingsPersona(
  draft: SettingsPersonaDraft, config: PersonalityConfig, locale: LanguageCode, restoredFields?: string[],
): SettingsPersonaDraft {
  let form = draft;
  if (isFreeform(config) !== isFreeform(draft.config)) {
    // A pending description, research choices and accepted sources belong to the structured draft.
    const { alternate, copy, ...previous } = draft;
    const restored = alternate ?? {
      config, authoredFields: [], creation: resetSettingsDescription(draft).creation,
    };
    form = { ...restored, alternate: previous, copy };
  }
  const fields = new Set(form.authoredFields);
  if (!restoredFields) markChanges(form.config, config, form.origin ? undefined : blank, fields);
  return {
    ...form,
    creation: { ...form.creation, authoringLocale: form.creation.authoringLocale ?? draft.creation.authoringLocale ?? locale },
    config,
    authoredFields: restoredFields ?? [...fields],
  };
}

export function authoredGenerationInput(draft: SettingsPersonaDraft): PersonalityConfig | undefined {
  if (isFreeform(draft.config) || !draft.authoredFields.length) return undefined;
  return personalityConfigSchema.parse(overlay(blank, draft.config, new Set(draft.authoredFields)));
}

/** Clear only the in-progress description, keeping the current form and its accepted provenance. */
export function resetSettingsDescription(draft: SettingsPersonaDraft): SettingsPersonaDraft {
  return {
    ...draft,
    creation: {
      ...createEmptyCreationDraft(),
      personaId: draft.creation.personaId,
      revision: draft.creation.revision,
      authoringLocale: draft.creation.authoringLocale,
      researchPreference: draft.creation.researchPreference,
    },
  };
}

export function applySettingsGeneration(
  draft: SettingsPersonaDraft, result: GeneratedPersonaDraft,
): SettingsPersonaDraft {
  if (result.personaId !== draft.creation.personaId || result.revision !== draft.creation.revision) {
    throw new Error('Generation result does not belong to this draft revision');
  }
  const { originalDescription, intent, referenceDossier } = result;
  const next = resetSettingsDescription(draft);
  const proposal = { ...result.config, registers: { ...blank.registers, ...result.config.registers } };
  return {
    ...next,
    creation: {
      ...next.creation, authoringLocale: result.authoringLocale, revision: result.revision + 1,
    },
    config: personalityConfigSchema.parse(overlay(proposal, draft.config, new Set(draft.authoredFields))),
    origin: { originalDescription, intent, referenceDossier },
  };
}
