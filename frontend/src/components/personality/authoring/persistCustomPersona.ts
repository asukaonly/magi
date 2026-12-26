import { presentationSchema } from './personaPresentation';
import type { ApiResponse } from '@/api/client';
import { getRuntimeGeneration } from '@/runtime/config';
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

type PersonaSnapshot = Omit<PersonaDetail, 'config'> & { config: PersonalityConfig };

export function requirePersonaSnapshot(response: ApiResponse<PersonaDetail>, id: string): PersonaSnapshot {
  const detail = response.data;
  if (response.success !== true || !detail || detail.persona_id !== id || detail.deleted_at != null ||
      !Number.isFinite(detail.updated_at) || detail.updated_at < 0) {
    throw new Error('Invalid persona snapshot');
  }
  return { ...detail, ...presentationSchema.parse(detail), config: personalityConfigSchema.parse(detail.config) };
}

interface PersonaSubmission {
  personaId: string;
  config: PersonalityConfig;
  expectedUpdatedAt?: number;
  presentationLocale?: LanguageCode;
  custom?: CustomPersonaWrite;
}

function checkedReceipt(response: ApiResponse<PersonaDetail>, submission: PersonaSubmission) {
  const { personaId, config, expectedUpdatedAt, custom } = submission;
  const detail = requirePersonaSnapshot(response, personaId);
  if ((expectedUpdatedAt !== undefined && detail.updated_at <= expectedUpdatedAt) ||
      (submission.presentationLocale && detail.locale !== submission.presentationLocale) ||
      storedConfig(detail.config) !== storedConfig(config) ||
      (custom && (detail.is_builtin !== false || detail.locale !== custom.locale ||
        canonical(detail.reference_dossier ?? null) !== canonical(custom.referenceDossier ?? null)))) {
    throw Object.assign(new Error('The stored persona differs from the submitted draft'), { status: 409 });
  }
  return detail;
}

async function commitDraft(
  submission: PersonaSubmission,
  write: () => Promise<ApiResponse<PersonaDetail>>,
): Promise<PersonaSnapshot> {
  const owner = getRuntimeGeneration();
  let response: ApiResponse<PersonaDetail>;
  try {
    response = await write();
  } catch (error) {
    const lostResponse = typeof error === 'object' && error !== null && 'kind' in error && error.kind === 'network';
    const retryConflict = submission.expectedUpdatedAt !== undefined && isPersonaConflict(error);
    if (owner !== getRuntimeGeneration() || (!lostResponse && !retryConflict)) throw error;
    // A disconnected write might have committed. Re-read once without repeating the write.
    try {
      const latest = await personasApi.get(submission.personaId);
      return checkedReceipt(latest, submission);
    } catch {
      throw error;
    }
  }
  return checkedReceipt(response, submission);
}

export function persistPersonaEdit(
  personaId: string, config: PersonalityConfig, expectedUpdatedAt: number, presentationLocale: LanguageCode,
) {
  return commitDraft({ personaId, config, expectedUpdatedAt, presentationLocale }, () => personasApi.update(personaId, {
    presentation_locale: presentationLocale,
    expected_updated_at: expectedUpdatedAt,
    name: config.name,
    config_json: JSON.stringify(config),
  }));
}

/** Save exactly this revision, even when a previous acknowledgement was lost. */
export async function persistCustomPersona(draft: CustomPersonaWrite): Promise<PersonaSnapshot> {
  const { saved, personaId } = draft;
  const config_json = JSON.stringify(draft.config);
  if (saved && (!Number.isFinite(saved.updatedAt) || saved.updatedAt < 0 ||
      !Number.isSafeInteger(saved.revision) || saved.revision < 1 || saved.revision > draft.revision)) {
    throw new Error('Invalid persona save point');
  }
  const submission = { personaId, config: draft.config, custom: draft };
  if (!saved) {
    return commitDraft(submission, () => personasApi.create({
      persona_id: personaId,
      slug: draft.slug,
      config_json,
      locale: draft.locale,
      reference_dossier: draft.referenceDossier,
    }));
  }
  if (saved.revision === draft.revision) {
    return checkedReceipt(await personasApi.get(personaId), submission);
  }
  return commitDraft({ ...submission, expectedUpdatedAt: saved.updatedAt }, () => personasApi.update(personaId, {
    expected_updated_at: saved.updatedAt,
    config_json,
    reference_dossier: draft.referenceDossier ?? null,
  }));
}
