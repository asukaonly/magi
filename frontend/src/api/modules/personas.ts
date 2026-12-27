/**
 * Persona registry API – wraps /api/personas/* endpoints.
 *
 * All persona CRUD, active-persona management, seed previews, and seeding
 * are routed through UUID-keyed persona registry.
 */
import { z } from 'zod';
import { api, unwrapGatewayPayload, type ApiResponse } from '../client';
import type { LLMConfig } from './config';
import type { PreviewTurn, TrialReceipt } from './chatPreview';
import { getRuntimeConfig } from '@/runtime/config';

// ---------------------------------------------------------------------------
// Personality config types (schema of a persona's `config` field)
// ---------------------------------------------------------------------------

const identityCoreSchema = z.object({
  identity_statement: z.string(),
  values_loved: z.array(z.string()),
  values_rejected: z.array(z.string()),
  attention_biases: z.array(z.string()),
});

const idiolectSchema = z.object({
  sentence_style: z.string(),
  vocab_available: z.array(z.string()),
  vocab_avoided: z.array(z.string()),
  structural_quirks: z.array(z.string()),
  chattiness: z.number().min(0).max(1).optional(),
});

const registerSchema = z.object({
  description: z.string(),
  behavior: z.string(),
  examples: z.array(z.string()),
});

const shiftSchema = z.object({
  when: z.string(),
  shift: z.string(),
  serious_clamp: z.boolean(),
});

const growthSchema = z.object({
  familiar: z.string(),
  close: z.string(),
  turning_point: z.string(),
});

const bootstrapSchema = z.object({
  style_instruction: z.string(),
  opening_line: z.string(),
  max_rounds: z.number(),
  opening_examples: z.array(z.string()).optional(),
});

export const personalityConfigSchema = z.object({
  name: z.string(),
  avatar: z.string(),
  description: z.string(),
  appearance_prompt: z.string(),
  identity_core: identityCoreSchema,
  idiolect: idiolectSchema,
  registers: z.record(z.string(), registerSchema),
  situational_shifts: z.array(shiftSchema),
  closeness_growth: growthSchema,
  interim_lines: z.record(z.string(), z.array(z.string())),
  bootstrap: bootstrapSchema.nullable(),
});

export type IdentityCore = z.infer<typeof identityCoreSchema>;
export type Idiolect = z.infer<typeof idiolectSchema>;
export type PersonaRegister = z.infer<typeof registerSchema>;
export type SituationalShift = z.infer<typeof shiftSchema>;
export type ClosenessGrowth = z.infer<typeof growthSchema>;
export type BootstrapConfig = z.infer<typeof bootstrapSchema>;
export type PersonalityConfig = z.infer<typeof personalityConfigSchema>;

export const relationshipNormSchema = z.object({
  norm_id: z.string(),
  category: z.enum(['style', 'boundary', 'shared_moment']),
  content: z.string(),
  evidence_text: z.string(),
  confidence: z.number(),
  created_at: z.number(),
  updated_at: z.number(),
});

export const personaRelationshipSummarySchema = z.object({
  persona_id: z.string(),
  stage: z.enum(['initial', 'familiar', 'close']),
  total_interactions: z.number(),
  active_days: z.number(),
  turning_point_reached: z.boolean(),
  norms: z.array(relationshipNormSchema),
});

const deleteNormResponseSchema = z.object({
  success: z.boolean(),
  deleted: z.boolean(),
});

export type RelationshipNormCategory = 'style' | 'boundary' | 'shared_moment';
export type PersonaClosenessStage = 'initial' | 'familiar' | 'close';
export type RelationshipNormItem = z.infer<typeof relationshipNormSchema>;
export type PersonaRelationshipSummary = z.infer<typeof personaRelationshipSummarySchema>;

export const personaReferenceKindSchema = z.enum([
  'fictional_reference', 'public_person_reference', 'private_person_reference',
]);
export const personaFidelitySchema = z.enum(['traits', 'natural', 'faithful']);
export const researchPreferenceSchema = z.enum(['auto', 'disabled', 'required']);
export const personaExpressionSchema = z.enum(['low', 'balanced', 'high_contextual']);
export const referenceAliasesSchema = z.array(z.string().trim().min(1).max(160)).max(4);
export const referenceWorkAliasesSchema = z.array(z.string().trim().min(1).max(240)).max(4);
export const discoveryStatusSchema = z.enum(['completed', 'partial', 'unavailable']).nullish();
const referenceIdentityStatus = z.enum(['verified', 'ambiguous', 'unverified']);
const referenceGroundingStatus = z.enum(['disabled', 'model_prior', 'verified', 'unavailable', 'insufficient']);
const confidence = z.number().min(0).max(1);

const referenceFields = z.object({
  source_kind: personaReferenceKindSchema,
  name: z.string().trim().min(1).max(160),
  work_title: z.string().max(240).nullish(),
  version: z.string().max(240).nullish(),
  context: z.string().max(1000).nullish(),
  aliases: referenceAliasesSchema.optional(),
  work_aliases: referenceWorkAliasesSchema.optional(),
});
const referenceIdentity = referenceFields.extend({
  source_kind: z.enum(['fictional_reference', 'public_person_reference']),
});
const confirmedReference = referenceFields.extend({ user_confirmed: z.literal(true) });
const referenceCandidate = referenceFields.extend({ candidate_id: z.string().min(1), confidence });

export const personaIntentResolutionSchema = z.object({
  status: z.enum(['original', 'resolved', 'ambiguous', 'unknown']),
  candidates: z.array(referenceCandidate),
  selected_candidate_id: z.string().nullish(),
  confidence,
  requires_confirmation: z.boolean(),
  reference_focus: z.string().max(500).optional(),
  explicit_constraints: z.array(z.string()),
});

const publicSourceUrl = z.url({ protocol: /^https?$/ }).max(2000).refine((value) => {
  try {
    const url = new URL(value);
    return !url.username && !url.password;
  } catch {
    return false;
  }
});
export const personaReferenceSourceSchema = z.object({
  source_id: z.string().min(1),
  url: publicSourceUrl,
  fetch_status: z.enum(['fetched', 'failed']).optional(),
  final_url: publicSourceUrl.nullish(),
  truncated: z.boolean().optional(),
  title: z.string(),
  domain: z.string(),
  source_type: z.string(),
  authority: confidence,
  directness: confidence,
  summary: z.string(),
  retrieved_at: z.string(),
  user_provided: z.boolean(),
  warnings: z.array(z.string()),
});

export const personaReferenceDossierSchema = z.object({
  schema_version: z.number().int(),
  reference_fingerprint: z.string().min(1),
  identity_status: referenceIdentityStatus,
  grounding_status: referenceGroundingStatus,
  research_level: z.enum(['none', 'identity', 'representative', 'full']),
  canonical_identity: referenceIdentity.nullish(),
  discovery_status: discoveryStatusSchema,
  identity_mismatch: z.boolean().optional(),
  model_inferences: z.array(z.string().max(500)).max(8).optional(),
  adaptations: z.array(z.string().max(500)).max(8).optional(),
  profile_dimensions: z.record(z.string(), z.array(z.string())),
  evidence: z.array(z.object({
    dimension: z.string(),
    claim: z.string(),
    source_ids: z.array(z.string()),
    citations: z.array(z.object({
      source_id: z.string().min(1), excerpt: z.string().min(1).max(300),
    })).max(8).optional(),
    support: z.enum(['verified', 'limited', 'event']).optional(),
    confidence,
  })),
  unknowns: z.array(z.string()),
  contradictions: z.array(z.string()),
  sources: z.array(personaReferenceSourceSchema),
  coverage: confidence,
  volatility: z.enum(['stable', 'evolving', 'current', 'unknown']),
  sufficient: z.boolean(),
  warning: z.string().nullish(),
});

export const personaIdentityVerificationSchema = z.object({
  status: referenceIdentityStatus,
  canonical_identity: referenceIdentity.nullish(),
  discovery_status: discoveryStatusSchema,
  alternatives: z.array(referenceIdentity),
  confidence,
  requires_confirmation: z.boolean(),
  reference_fingerprint: z.string().nullish(),
  sources: z.array(personaReferenceSourceSchema),
  warning: z.string().nullish(),
});

const resolutionResponse = z.object({
  success: z.literal(true),
  message: z.string(),
  data: personaIntentResolutionSchema.refine(({ status, requires_confirmation, candidates }) => {
    if (status === 'original') return !requires_confirmation && !candidates.length;
    if (!requires_confirmation || (status === 'resolved' && candidates.length !== 1)) return false;
    return new Set(candidates.map((entry) => entry.candidate_id)).size === candidates.length;
  }),
});

const verificationResponse = z.object({
  success: z.literal(true),
  message: z.string(),
  data: personaIdentityVerificationSchema,
});

export const personaGenerationIntentSchema = z.object({
  source_kind: z.union([z.literal('original'), personaReferenceKindSchema]),
  reference: confirmedReference.nullish(),
  description_only: z.boolean().optional(),
  fidelity_level: personaFidelitySchema,
  reference_focus: z.string().max(500).optional(),
  expression_level: personaExpressionSchema,
  research: z.object({
    preference: researchPreferenceSchema,
    force_refresh: z.boolean(),
    reference_urls: z.array(z.string()),
    identity_confidence: confidence,
    identity_ambiguous: z.boolean(),
    identity_verified: z.boolean(),
    reference_modified: z.boolean(),
    verification_fingerprint: z.string().nullish(),
  }),
  explicit_constraints: z.array(z.string()),
});

export type PersonaReferenceKind = z.infer<typeof personaReferenceKindSchema>;
export type PersonaFidelityLevel = z.infer<typeof personaFidelitySchema>;
export type PersonaResearchPreference = z.infer<typeof researchPreferenceSchema>;
export type PersonaReferenceCandidate = z.infer<typeof referenceCandidate>;
export type PersonaIntentResolution = z.infer<typeof personaIntentResolutionSchema>;
export type PersonaResolutionStatus = PersonaIntentResolution['status'];
export type PersonaReference = z.infer<typeof confirmedReference>;
export type ReferenceIdentityStatus = z.infer<typeof referenceIdentityStatus>;
export type ReferenceGroundingStatus = z.infer<typeof referenceGroundingStatus>;
export type PersonaReferenceIdentity = z.infer<typeof referenceIdentity>;
export type PersonaReferenceSource = z.infer<typeof personaReferenceSourceSchema>;
export type PersonaReferenceDossier = z.infer<typeof personaReferenceDossierSchema>;
export type PersonaIdentityVerification = z.infer<typeof personaIdentityVerificationSchema>;
export type PersonaGenerationIntent = z.infer<typeof personaGenerationIntentSchema>;
export type PersonaExpressionLevel = PersonaGenerationIntent['expression_level'];

export interface PersonaIntentResolveRequest {
  description: string;
  target_language?: string;
  llm_override?: LLMConfig;
}

export interface PersonaIdentityVerifyRequest {
  description: string;
  reference: PersonaReference;
  target_language?: string;
  reference_urls?: string[];
  llm_override?: LLMConfig;
}

export interface AIGenerateRequest {
  description: string;
  target_language?: string;
  current_config?: PersonalityConfig;
  llm_override?: LLMConfig;
  draft_id?: string;
  request_id?: string;
  intent?: PersonaGenerationIntent;
}

export interface PersonaAdjustmentRequest {
  current_config: PersonalityConfig;
  instruction: string;
  target?: {
    active_register?: TrialReceipt['active_register'];
    sample?: { history: PreviewTurn[]; question: string; reply: string };
  };
  scope?: 'auto' | 'voice' | 'expression' | 'behavior';
  target_language?: string;
  intent?: PersonaGenerationIntent;
  public_reference?: PersonaReferenceIdentity;
  llm_override?: LLMConfig;
}

export const PERSONA_GENERATION_STAGE_IDS = [
  'base',
  'registers',
  'dynamics',
  'bootstrap',
  'appearance',
  'integrate',
] as const;

export type PersonaGenerationStageId = (typeof PERSONA_GENERATION_STAGE_IDS)[number];

const generationStageSchema = z.object({
  stage_id: z.string().min(1),
  label: z.string().optional(),
  status: z.string().min(1),
});
export type PersonaGenerationStage = z.infer<typeof generationStageSchema>;

export interface PersonalityGenerateResponse {
  success: boolean;
  message: string;
  data?: PersonalityConfig;
  stages?: PersonaGenerationStage[];
  reference_dossier?: PersonaReferenceDossier;
}

const generationJobSchema = z.object({
  job_id: z.string().min(1),
  draft_id: z.string().min(1).optional(),
  request_id: z.string().min(1).optional(),
  status: z.enum(['pending', 'running', 'completed', 'failed']),
  stages: z.array(generationStageSchema),
  created_at: z.number().optional(),
  updated_at: z.number().optional(),
  data: personalityConfigSchema.optional(),
  error: z.string().optional(),
  error_code: z.string().optional(),
  reference_dossier: personaReferenceDossierSchema.optional(),
});

export type PersonalityGenerationJobSnapshot = z.infer<typeof generationJobSchema>;

const generationJobResponseSchema = z.object({
  success: z.literal(true),
  message: z.string(),
  data: generationJobSchema,
  stages: z.array(generationStageSchema).nullish(),
});

export type PersonalityGenerationJobResponse = z.infer<typeof generationJobResponseSchema>;

export type PersonalityGenerationProgressCallback = (snapshot: PersonalityGenerationJobSnapshot) => void;

export interface PersonalityGenerationJobError extends Error {
  code?: string;
  generationJobId?: string;
  terminal: boolean;
}

function expiredGenerationJob(): PersonalityGenerationJobError {
  const failure = generationJobError(new Error('The submitted persona generation job is no longer available'), true);
  failure.code = 'PERSONA_JOB_UNAVAILABLE';
  return failure;
}

function parseGenerationJob(response: unknown): PersonalityGenerationJobResponse {
  const parsed = generationJobResponseSchema.safeParse(response);
  if (!parsed.success) throw expiredGenerationJob();
  return parsed.data;
}

async function readGenerationJob(
  request: AIGenerateRequest,
  jobId?: string,
): Promise<PersonalityGenerationJobSnapshot> {
  let result: PersonalityGenerationJobResponse;
  try {
    result = jobId
      ? await personasApi.getGenerationJob(jobId)
      : await personasApi.startGenerationJob(request);
  } catch (error) {
    const status = error && typeof error === 'object' && 'status' in error ? error.status : undefined;
    if ((jobId && status === 404) || status === 409) throw expiredGenerationJob();
    if (error instanceof Error && 'terminal' in error && error.terminal === true) throw error;
    throw generationJobError(error, false, jobId);
  }
  const job = result.data;
  if ((jobId && jobId !== job.job_id) ||
      (request.request_id && request.request_id !== job.request_id) ||
      (request.draft_id && request.draft_id !== job.draft_id)) {
    throw expiredGenerationJob();
  }
  return job;
}

const GENERATION_JOB_POLL_MS = 1000;
const GENERATION_JOB_TIMEOUT_MS = 600000;

const wait = (ms: number): Promise<void> => new Promise((resolve) => window.setTimeout(resolve, ms));
const AVATAR_IMAGE_FILENAME_RE = /\.(?:avif|gif|jpe?g|png|svg|webp)$/i;

function generationJobError(
  error: unknown,
  terminal: boolean,
  generationJobId?: string,
): PersonalityGenerationJobError {
  const message =
    error instanceof Error && error.message
      ? error.message
      : String(error || 'Personality generation failed');
  const wrapped = new Error(message) as PersonalityGenerationJobError;
  wrapped.terminal = terminal;
  wrapped.generationJobId = generationJobId;
  if (error && typeof error === 'object' && 'code' in error) {
    const code = (error as { code?: unknown }).code;
    if (typeof code === 'string') {
      wrapped.code = code;
    }
  }
  return wrapped;
}

// ---------------------------------------------------------------------------
// Personality config defaults
// ---------------------------------------------------------------------------

export const DEFAULT_IDENTITY_CORE: IdentityCore = {
  identity_statement: '',
  values_loved: [],
  values_rejected: [],
  attention_biases: [],
};

export const DEFAULT_IDIOLECT: Idiolect = {
  sentence_style: '',
  vocab_available: [],
  vocab_avoided: [],
  structural_quirks: [],
  chattiness: 0.5,
};

export const DEFAULT_CLOSENESS_GROWTH: ClosenessGrowth = {
  familiar: '',
  close: '',
  turning_point: '',
};

export const DEFAULT_PERSONALITY_CONFIG: PersonalityConfig = {
  name: 'AI Assistant',
  avatar: '',
  description: '',
  appearance_prompt: '',
  identity_core: DEFAULT_IDENTITY_CORE,
  idiolect: DEFAULT_IDIOLECT,
  registers: {
    chat: { description: '', behavior: '', examples: [] },
    analysis: { description: '', behavior: '', examples: [] },
    task: { description: '', behavior: '', examples: [] },
    emotional: { description: '', behavior: '', examples: [] },
    crisis: { description: '', behavior: '', examples: [] },
  },
  situational_shifts: [],
  closeness_growth: DEFAULT_CLOSENESS_GROWTH,
  interim_lines: {},
  bootstrap: null,
};

// ---------------------------------------------------------------------------
// Registry types
// ---------------------------------------------------------------------------

export interface PersonaSummary {
  persona_id: string;
  name: string;
  slug: string;
  locale: string;
  avatar_path: string;
  group_name: string;
  sort_order: number;
  is_builtin: boolean;
  seed_slug?: string | null;
  description: string;
  deleted_at?: number | null;
}

export interface PersonaDetail {
  default_name: string;
  has_translations: boolean;
  persona_id: string;
  name: string;
  slug: string;
  locale: string;
  config: Record<string, unknown>;
  avatar_path: string;
  group_name: string;
  sort_order: number;
  is_builtin: boolean;
  seed_slug: string | null;
  created_at: number;
  updated_at: number;
  deleted_at?: number | null;
  reference_dossier?: PersonaReferenceDossier | null;
}

export interface PersonaListResponse {
  success: boolean;
  data: PersonaSummary[];
}

export interface PersonaDetailResponse {
  success: boolean;
  data: PersonaDetail | null;
}

export interface ActivePersonaResponse {
  success: boolean;
  persona_id: string | null;
}

export interface SeedPreview {
  seed_slug: string;
  name: string;
  description: string;
  avatar: string;
  group: string;
  order: number;
  default?: boolean;
  recommended?: boolean;
  is_default?: boolean;
  is_recommended?: boolean;
}

export interface SeedPreviewResponse {
  success: boolean;
  data: SeedPreview[];
}

export interface SeedResponse {
  success: boolean;
  created_ids: string[];
}

export interface ActivePersonaResponse {
  success: boolean;
  persona_id: string | null;
}

export const selectDefaultSeedPreview = (previews: SeedPreview[]): SeedPreview | undefined =>
  [...previews].sort((left, right) => {
    const leftMarked = left.default || left.recommended || left.is_default || left.is_recommended;
    const rightMarked = right.default || right.recommended || right.is_default || right.is_recommended;
    if (Boolean(leftMarked) !== Boolean(rightMarked)) {
      return leftMarked ? -1 : 1;
    }
    if (left.order !== right.order) {
      return left.order - right.order;
    }
    return left.name.localeCompare(right.name);
  })[0];

// ---------------------------------------------------------------------------
// API
// ---------------------------------------------------------------------------

export const personasApi = {
  /** List all registered personas. */
  list: (options?: { includeDeleted?: boolean }) => api.get<PersonaSummary[]>('/personas/', {
    params: options?.includeDeleted ? { include_deleted: true } : undefined,
  }),

  /** Get full detail for a persona by ID. */
  get: (personaId: string, options?: { includeDeleted?: boolean }) => api.get<PersonaDetail>(
    '/personas/' + personaId,
    options?.includeDeleted ? { params: { include_deleted: true } } : undefined,
  ),

  /** Create a new custom persona. Returns detail including assigned persona_id. */
  create: (payload: {
    persona_id?: string;
    config_json: string;
    locale?: string;
    slug?: string;
    reference_dossier?: PersonaReferenceDossier;
  }) =>
    api.post<PersonaDetail>('/personas/', payload),

  /** Update mutable fields of an existing persona. */
  update: async (
    personaId: string,
    payload: {
      expected_updated_at: number;
      presentation_locale?: 'zh' | 'en';
      name?: string;
      config_json?: string;
      slug?: string;
      avatar_path?: string;
      sort_order?: number;
      reference_dossier?: PersonaReferenceDossier | null;
    },
  ) => {
    if (payload.sort_order !== undefined && !Number.isSafeInteger(payload.sort_order)) {
      throw new RangeError('Persona order must be a safe integer');
    }
    return api.put<PersonaDetail>('/personas/' + personaId, payload);
  },

  /** Delete a persona (cannot delete the active one). */
  delete: (personaId: string, expectedUpdatedAt: number) => api.delete('/personas/' + personaId, {
    params: { expected_updated_at: expectedUpdatedAt },
  }),

  /** Fetch closeness stage, interaction stats, and dynamic shared norms for a persona. */
  getRelationship: async (personaId: string, signal?: AbortSignal): Promise<PersonaRelationshipSummary> => {
    const payload = unwrapGatewayPayload(
      await api.get<unknown>(`/personas/${encodeURIComponent(personaId)}/relationship`, { signal }),
    );
    const parsed = personaRelationshipSummarySchema.parse(payload);
    if (parsed.persona_id !== personaId) {
      throw new Error('Relationship persona mismatch');
    }
    return parsed;
  },

  /** Delete one learned relationship norm for a persona. */
  deleteRelationshipNorm: async (personaId: string, normId: string): Promise<boolean> => {
    const response = await api.delete<unknown>(
      `/personas/${encodeURIComponent(personaId)}/relationship/norms/${encodeURIComponent(normId)}`,
    );
    return deleteNormResponseSchema.parse(response).deleted;
  },

  /** Get the active persona ID. Returns persona_id at the top level. */
  getActive: async (): Promise<ActivePersonaResponse> =>
    unwrapGatewayPayload(await api.get<ActivePersonaResponse>('/personas/active')),

  /** Switch the active persona. Returns persona_id at the top level. */
  setActive: async (personaId: string): Promise<ActivePersonaResponse> =>
    unwrapGatewayPayload(await api.put<ActivePersonaResponse>('/personas/active', { persona_id: personaId })),

  /** Get lightweight seed previews (for onboarding). */
  seedPreviews: (locale: string = 'en') =>
    api.get<SeedPreview[]>('/personas/seed-previews', { locale }),

  /** Seed builtin personas from bundled presets (idempotent). */
  seed: (locale: string = 'en') =>
    api.post<SeedResponse>('/personas/seed', null, { params: { locale } }),

  /** Fetch full preset config by seed slug and locale (for onboarding form). */
  getPresetConfig: (seedSlug: string, locale: string = 'en') =>
    api.get<PersonalityConfig>(`/personalities/${seedSlug}`, { lang: locale }),

  // -----------------------------------------------------------------------
  // Avatar helpers
  // -----------------------------------------------------------------------

  /** Resolve an avatar value to a full URL. */
  getAvatarUrl: (avatar?: string): string => {
    const value = (avatar || '').trim();
    if (!value) return '';
    if (value.startsWith('http://') || value.startsWith('https://') || value.startsWith('data:image/')) {
      return value;
    }
    const origin = getRuntimeConfig().apiBaseUrl.replace(/\/api$/, '');
    if (value.startsWith('/')) return `${origin}${value}`;
    if (!AVATAR_IMAGE_FILENAME_RE.test(value)) return '';
    return `${origin}/static/avatars/${encodeURIComponent(value)}`;
  },

  /** Upload an avatar image. */
  uploadAvatar: (file: File) => {
    const formData = new FormData();
    formData.append('file', file);
    return api.post<{ filename: string; url: string }>('/personalities/avatar/upload', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  },

  // -----------------------------------------------------------------------
  // Personality generation & bootstrap
  // -----------------------------------------------------------------------

  /** AI-generate a personality config from a description. */
  generate: (request: AIGenerateRequest) =>
    api.post<PersonalityConfig>('/personality/generate', request, {
      timeout: GENERATION_JOB_TIMEOUT_MS,
    }) as Promise<PersonalityGenerateResponse>,

  /** Resolve whether a free-text description refers to an existing prototype. */
  resolveGenerationIntent: async (request: PersonaIntentResolveRequest): Promise<ApiResponse<PersonaIntentResolution>> =>
    resolutionResponse.parse(await api.post<unknown>('/personality/generation-intents/resolve', request, {
      timeout: 30000,
    })),

  /** Verify a selected public or fictional reference using public sources. */
  verifyReferenceIdentity: async (request: PersonaIdentityVerifyRequest): Promise<ApiResponse<PersonaIdentityVerification>> =>
    verificationResponse.parse(await api.post<unknown>('/personality/generation-intents/verify', request, {
      timeout: 90000,
    })),

  /** Apply a scoped change to an unsaved persona draft. */
  adjust: async (request: PersonaAdjustmentRequest, signal?: AbortSignal): Promise<PersonalityGenerateResponse> =>
    z.object({ success: z.literal(true), message: z.string(), data: personalityConfigSchema }).parse(
      await api.post<unknown>('/personality/adjust', request, { timeout: 120000, signal }),
    ),

  /** Start AI personality generation as a background job. */
  startGenerationJob: (request: AIGenerateRequest) =>
    api.post<unknown>('/personality/generation-jobs', request, {
      timeout: 20000,
    }).then(parseGenerationJob),

  /** Poll AI personality generation status. */
  getGenerationJob: (jobId: string) =>
    api.get<unknown>(`/personality/generation-jobs/${encodeURIComponent(jobId)}`, {
      timeout: 20000,
    }).then(parseGenerationJob),

  /** AI-generate a personality config with real backend stage progress. */
  generateWithProgress: async (
    request: AIGenerateRequest,
    onProgress?: PersonalityGenerationProgressCallback,
    existingJobId?: string,
  ): Promise<PersonalityGenerateResponse> => {
    let snapshot = await readGenerationJob(request, existingJobId);
    onProgress?.(snapshot);

    const startedAt = Date.now();
    while (snapshot.status !== 'completed' && snapshot.status !== 'failed') {
      if (Date.now() - startedAt > GENERATION_JOB_TIMEOUT_MS) {
        throw generationJobError(
          new Error('Personality generation timed out'),
          false,
          snapshot.job_id,
        );
      }
      await wait(GENERATION_JOB_POLL_MS);
      snapshot = await readGenerationJob(request, snapshot.job_id);
      onProgress?.(snapshot);
    }

    if (snapshot.status === 'failed') {
      const error = generationJobError(
        new Error(snapshot.error || 'Personality generation failed'),
        true,
        snapshot.job_id,
      );
      error.code = snapshot.error_code;
      throw error;
    }
    if (!snapshot.data) {
      throw generationJobError(
        new Error('Personality generation completed without a result'),
        true,
        snapshot.job_id,
      );
    }
    return {
      success: true,
      message: 'AI personality configuration generated successfully',
      data: snapshot.data,
      stages: snapshot.stages,
      reference_dossier: snapshot.reference_dossier,
    };
  },

  /** Get a greeting from the active persona. */
  getGreeting: () =>
    api.get<{
      name: string;
      avatar?: string;
      needs_bootstrap?: boolean;
      needs_bootstrap_init?: boolean;
      bootstrap_completed?: boolean;
    }>('/personality/greeting'),

  /** Init a bootstrap session for the active persona. */
  bootstrapInit: (sessionId: string, userId: string = 'default_user') =>
    api.post<{
      bootstrap_active: boolean;
      opening: string | null;
      startup_state?: string;
      deferred_reason?: string | null;
    }>('/personality/bootstrap/init', {
      session_id: sessionId,
      user_id: userId,
    }, {
      timeout: 20000,
    }),
};

export default personasApi;
