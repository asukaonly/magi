import { z } from 'zod';
import { isRecord } from '@/utils/value-guards';
import { personaReferenceDossierSchema, type PersonaReferenceDossier, type PersonalityConfig } from '@/api/modules/personas';

export const presentationSchema = z.object({
  locale: z.enum(['en', 'zh']),
  default_name: z.string(),
  is_builtin: z.boolean(),
  has_translations: z.boolean(),
});

export type PersonaPresentation = z.infer<typeof presentationSchema>;

export interface PersonaBaseline {
  id: string;
  revision: number;
  config: PersonalityConfig;
  presentation: PersonaPresentation;
  referenceDossier?: PersonaReferenceDossier | 'invalid';
}

// A broken reference record must not prevent editing the saved persona itself.
export function readReferenceDossier(raw: unknown): PersonaBaseline['referenceDossier'] {
  if (raw == null) return undefined;
  const result = personaReferenceDossierSchema.safeParse(raw);
  return result.success ? result.data : 'invalid';
}

/** Mirror the registry's two self-name slots, never replace arbitrary mentions. */
export function bindDisplayName(config: PersonalityConfig, old: string, name: string, builtin: boolean) {
  if (!old || old === name || config.identity_core.prompt_mode === 'freeform') return;
  const core = config.identity_core;
  let paired = false;
  const text = config.bootstrap?.opening_line ?? '';
  for (const prefix of ['我是', '我叫', "I'm ", 'I am ']) {
    const start = prefix + old;
    if (config.bootstrap && text.startsWith(start) && (text === start || '。，！？、,.!? '.includes(text[start.length]))) {
      config.bootstrap.opening_line = prefix + name + text.slice(start.length);
      paired = true;
      break;
    }
  }
  if ((builtin || paired) && core.identity_statement.startsWith(old)) {
    const tail = core.identity_statement.slice(old.length);
    if (!(old.charCodeAt(old.length - 1) <= 127 && /^[A-Za-z0-9]/.test(tail))) core.identity_statement = name + tail;
  }
}

export function renamedBaseline(baseline: PersonaBaseline, name: string): PersonalityConfig {
  const updated = structuredClone(baseline.config);
  bindDisplayName(updated, updated.name, name, baseline.presentation.is_builtin);
  updated.name = name;
  return updated;
}

export type PersonaEditImpact = 'presentation' | 'expression' | 'core';

export function editImpact(baseline: PersonaBaseline, next: PersonalityConfig): PersonaEditImpact {
  const expected = renamedBaseline(baseline, next.name);
  expected.description = next.description;
  expected.avatar = next.avatar;
  if (JSON.stringify(expected.identity_core) !== JSON.stringify(next.identity_core)) return 'core';
  return JSON.stringify(expected) === JSON.stringify(next) ? 'presentation' : 'expression';
}

export function mentionsPreviousName(config: PersonalityConfig, old: string) {
  if (!old || !config.name.trim() || config.name === old) return false;
  const { name, avatar: _avatar, ...fields } = config;
  const mentions = (input: unknown): boolean => {
    if (typeof input === 'string') return (name.includes(old) ? input.split(name).join('') : input).includes(old);
    if (Array.isArray(input)) return input.some(mentions);
    return isRecord(input) && Object.values(input).some(mentions);
  };
  return mentions(fields);
}
