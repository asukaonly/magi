import type { LanguageCode } from '@/api/modules/config';
import { personasApi, personalityConfigSchema, type PersonaDetail, type PersonaReferenceDossier, type PersonalityConfig } from '@/api/modules/personas';

export interface PersonaSavePoint {
  revision: number;
  updatedAt: number;
}

interface CustomPersonaWrite {
  personaId: string;
  slug?: string;
  locale: LanguageCode;
  config: PersonalityConfig;
  referenceDossier?: PersonaReferenceDossier;
  revision: number;
  saved?: PersonaSavePoint;
}

export function isPersonaConflict(error: unknown): boolean {
  return typeof error === 'object' && error !== null && 'status' in error &&
    (error.status === 409 || error.status === 428);
}

function canonical(value: unknown): string {
  return JSON.stringify(value, (_key: string, entry: unknown) => {
    if (!entry || typeof entry !== 'object' || Array.isArray(entry)) return entry;
    return Object.fromEntries(Object.entries(entry as Record<string, unknown>).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0));
  });
}

// Compare the public registry representation, including the loader's optional defaults.
function storedConfig(config: PersonalityConfig): string {
  const interim = Object.entries(config.interim_lines)
    .map(([key, lines]) => [key, lines.map((line) => line.trim()).filter(Boolean)] as const)
    .filter(([, lines]) => lines.length);
  return canonical({
    ...config,
    idiolect: { ...config.idiolect, chattiness: config.idiolect.chattiness ?? 0.5 },
    bootstrap: config.bootstrap && { ...config.bootstrap, opening_examples: config.bootstrap.opening_examples ?? [] },
    interim_lines: Object.fromEntries(interim),
  });
}

export function matchesStoredConfig(receipt: PersonalityConfig, submitted: PersonalityConfig): boolean {
  return storedConfig(receipt) === storedConfig(submitted);
}

function matches(snapshot: PersonaDetail | null | undefined, draft: CustomPersonaWrite): snapshot is PersonaDetail {
  const parsed = personalityConfigSchema.safeParse(snapshot?.config);
  return Boolean(snapshot && snapshot.persona_id === draft.personaId && !snapshot.is_builtin &&
    !snapshot.deleted_at && Number.isFinite(snapshot.updated_at) && snapshot.updated_at >= 0 &&
    snapshot.locale === draft.locale && parsed.success &&
    matchesStoredConfig(parsed.data, draft.config) &&
    canonical(snapshot.reference_dossier ?? null) === canonical(draft.referenceDossier ?? null));
}

/** Save exactly this revision, even when a previous acknowledgement was lost. */
export async function persistCustomPersona(draft: CustomPersonaWrite): Promise<PersonaDetail> {
  const { saved, personaId } = draft;
  const config_json = JSON.stringify(draft.config);
  if (saved && (!Number.isFinite(saved.updatedAt) || saved.updatedAt < 0 ||
      !Number.isSafeInteger(saved.revision) || saved.revision < 1 || saved.revision > draft.revision)) {
    throw new Error('Invalid persona save point');
  }
  const write = () => {
    if (!saved) {
      return personasApi.create({
        persona_id: personaId,
        slug: draft.slug,
        config_json,
        locale: draft.locale,
        reference_dossier: draft.referenceDossier,
      });
    }
    if (saved.revision === draft.revision) return personasApi.get(personaId);
    return personasApi.update(personaId, {
      expected_updated_at: saved.updatedAt,
      config_json,
      reference_dossier: draft.referenceDossier ?? null,
    });
  };
  const result = await write().catch(async (error: unknown) => {
    // A lost PUT acknowledgement is safe to recover only for the exact same content.
    if (!saved || saved.revision === draft.revision || !isPersonaConflict(error)) throw error;
    const latest = await personasApi.get(personaId);
    if (!matches(latest.data, draft)) throw error;
    return latest;
  });
  if (!result.success || !matches(result.data, draft)) {
    throw Object.assign(new Error('The stored persona differs from the submitted draft'), { status: 409 });
  }
  return result.data;
}
