import type { CommunicationLanguage, LanguageCode } from "@/api/modules/config";
import { z } from "zod";
import {
  discoveryStatusSchema,
  personaExpressionSchema,
  personaFidelitySchema,
  referenceAliasesSchema,
  referenceWorkAliasesSchema,
  personaGenerationIntentSchema,
  personaIntentResolutionSchema,
  personalityConfigSchema,
  personaReferenceDossierSchema,
  personaReferenceKindSchema,
  personaReferenceSourceSchema,
  researchPreferenceSchema,
  type PersonaFidelityLevel,
  type PersonaGenerationIntent,
  type PersonaIntentResolution,
  type PersonaReferenceCandidate,
  type PersonaReferenceKind,
} from "@/api/modules/personas";

export const FAKE_IP_COMPATIBILITY_REQUIRED = "FAKE_IP_COMPATIBILITY_REQUIRED";

const language = z.enum(["zh", "en"]);
const revision = z.number().int().positive();
export const customPersonaDraftSchema = z.object({
  personaId: z.uuid(),
  slug: z.string().min(1),
  name: z.string(),
  description: z.string(),
  config: personalityConfigSchema,
  originalDescription: z.string().optional(),
  intent: personaGenerationIntentSchema.optional(),
  referenceDossier: personaReferenceDossierSchema.optional(),
  revision: revision.optional(),
  authoringLocale: language.optional(),
  saved: z.object({ updatedAt: z.number().nonnegative(), revision }).optional(),
});
export type CustomPersonaDraft = z.infer<typeof customPersonaDraftSchema>;

export type GeneratedPersonaDraft = Omit<CustomPersonaDraft, "slug" | "saved"> & {
  revision: number;
  authoringLocale: LanguageCode;
};

export function personaAuthoringLocale(
  communicationLanguage: CommunicationLanguage,
  centerDefault: LanguageCode,
): LanguageCode {
  return communicationLanguage === "auto" ? centerDefault : communicationLanguage;
}

export function generationInProgress(phase?: string): boolean {
  return phase === "resolving" || phase === "verifying" || phase === "generating";
}

export const creationDraftSchema = z.object({
  draftId: z.string().min(1),
  authoringLocale: language.optional(),
  personaId: z.uuid(),
  phase: z.enum(["editing", "resolving", "reviewing", "verifying", "generating", "failed"]),
  description: z.string(),
  freeform: z.object({
    active: z.boolean(),
    name: z.string(),
    text: z.string(),
  }).optional(),
  resolution: personaIntentResolutionSchema.optional(),
  reference: z.object({
    candidateId: z.string().optional(),
    aliasesText: z.string().optional(),
    workAliasesText: z.string().optional(),
    sourceKind: z.union([z.literal("original"), personaReferenceKindSchema]),
    name: z.string(),
    workTitle: z.string(),
    version: z.string(),
    context: z.string(),
  }),
  referenceConfirmed: z.boolean(),
  descriptionOnly: z.boolean().optional(),
  fidelityLevel: personaFidelitySchema,
  expressionLevel: personaExpressionSchema.optional(),
  referenceFocus: z.string().max(500).optional(),
  researchPreference: researchPreferenceSchema,
  referenceUrlsText: z.string(),
  referenceModified: z.boolean(),
  identityVerified: z.boolean(),
  verificationChoice: z.enum(["offered", "selected"]).optional(),
  verificationFingerprint: z.string().optional(),
  verificationSources: z.array(personaReferenceSourceSchema),
  verificationWarning: z.string().optional(),
  discoveryStatus: discoveryStatusSchema,
  forceResearchRefresh: z.boolean(),
  constraintsText: z.string(),
  generationInput: personalityConfigSchema.nullable().optional(),
  generationRequestId: z.string().min(1).optional(),
  generationJobId: z.string().min(1).optional(),
  editingPersonaSlug: z.string().min(1).optional(),
  revision,
}).refine((draft) => !draft.freeform?.active || !generationInProgress(draft.phase));
export type PersonaCreationDraft = z.infer<typeof creationDraftSchema>;
export type FreeformDraft = NonNullable<PersonaCreationDraft["freeform"]>;
export type EditablePersonaReference = PersonaCreationDraft["reference"];

export type FakeIpCompatibilityRetry =
  | { kind: "verification"; draft: PersonaCreationDraft }
  | {
      kind: "generation";
      draft: PersonaCreationDraft;
      intent: PersonaGenerationIntent;
    };

export function errorCode(error: unknown): string | undefined {
  if (!error || typeof error !== "object" || !("code" in error)) {
    return undefined;
  }
  const code = (error as { code?: unknown }).code;
  return typeof code === "string" ? code : undefined;
}

export function createStableId(): string {
  return crypto.randomUUID();
}

export function createEmptyCreationDraft(): PersonaCreationDraft {
  return {
    draftId: createStableId(),
    personaId: createStableId(),
    phase: "editing",
    description: "",
    reference: {
      sourceKind: "original",
      name: "",
      workTitle: "",
      version: "",
      context: "",
    },
    referenceConfirmed: false,
    fidelityLevel: "natural",
    researchPreference: "auto",
    referenceUrlsText: "",
    referenceModified: false,
    identityVerified: false,
    verificationSources: [],
    forceResearchRefresh: false,
    constraintsText: "",
    revision: 1,
  };
}

export function splitConstraints(value: string): string[] {
  return value
    .split(/\n|；|;/)
    .map((item) => item.trim())
    .filter(
      (item, index, items) => Boolean(item) && items.indexOf(item) === index,
    );
}

function aliasLines(value = "") {
  return [...new Set(value.split("\n").map((line) => line.trim()).filter(Boolean))];
}

export function validReferenceAliases(reference: EditablePersonaReference) {
  return (Boolean(reference.workTitle.trim()) || !aliasLines(reference.workAliasesText).length) &&
    referenceAliasesSchema.safeParse(aliasLines(reference.aliasesText)).success &&
    referenceWorkAliasesSchema.safeParse(aliasLines(reference.workAliasesText)).success;
}

// Share exactly the same user-visible search terms between precheck and generation.
export function referenceAliases(reference: EditablePersonaReference) {
  if (reference.sourceKind === "original" || reference.sourceKind === "private_person_reference") return {};
  const aliases = aliasLines(reference.aliasesText);
  const workAliases = aliasLines(reference.workAliasesText);
  return {
    ...(aliases.length ? { aliases } : {}),
    ...(workAliases.length ? { work_aliases: workAliases } : {}),
  };
}

export function splitReferenceUrls(value: string): string[] {
  return value
    .split(/\n|,|，/)
    .map((item) => item.trim())
    .filter(
      (item, index, items) => Boolean(item) && items.indexOf(item) === index,
    );
}

export function referenceUrlsAreValid(value: string): boolean {
  const urls = splitReferenceUrls(value);
  if (urls.length > 4) return false;
  return urls.every((value) => {
    try {
      const url = new URL(value);
      return /^https?:\/\/[^/@\\]+(?:[/?#]|$)/.test(value) && !/\s/.test(value) && url.port !== "0" &&
        !url.username && !url.password && value.length <= 2000;
    } catch {
      return false;
    }
  });
}

export function canConfirmReference(draft: PersonaCreationDraft): boolean {
  if (!draft.referenceConfirmed) return false;
  if (draft.reference.sourceKind === "original") return true;
  const { name, workTitle, version, context } = draft.reference;
  if (!name.trim() || name.length > 160 || workTitle.length > 240 || version.length > 240 || context.length > 1000) return false;
  if (draft.reference.sourceKind === "private_person_reference") {
    return draft.fidelityLevel === "traits";
  }
  if (draft.reference.sourceKind === "public_person_reference" && draft.fidelityLevel === "natural") return false;
  if (!validReferenceAliases(draft.reference)) return false;
  return draft.researchPreference === "disabled"
    ? draft.fidelityLevel !== "faithful"
    : referenceUrlsAreValid(draft.referenceUrlsText);
}

export function buildGenerationIntent(
  draft: PersonaCreationDraft,
): PersonaGenerationIntent {
  const explicitConstraints = splitConstraints(draft.constraintsText);
  if (draft.reference.sourceKind === "original") {
    return {
      source_kind: "original",
      reference: null,
      fidelity_level: "natural",
      expression_level: "balanced",
      research: {
        preference: "disabled",
        force_refresh: false,
        reference_urls: [],
        identity_confidence: 1,
        identity_ambiguous: false,
        identity_verified: false,
        reference_modified: false,
        verification_fingerprint: null,
      },
      explicit_constraints: explicitConstraints,
    };
  }
  return {
    source_kind: draft.reference.sourceKind,
    reference: {
      source_kind: draft.reference.sourceKind,
      name: draft.reference.name.trim(),
      ...referenceAliases(draft.reference),
      work_title: draft.reference.workTitle.trim() || null,
      version: draft.reference.version.trim() || null,
      context: draft.reference.context.trim() || null,
      user_confirmed: true,
    },
    description_only: draft.descriptionOnly === true && draft.researchPreference === "disabled" &&
      draft.reference.sourceKind !== "private_person_reference",
    fidelity_level: draft.fidelityLevel,
    reference_focus: draft.referenceFocus?.trim() ?? "",
    expression_level: draft.expressionLevel ?? "balanced",
    research: {
      preference:
        draft.reference.sourceKind === "private_person_reference"
          ? "disabled"
          : draft.researchPreference,
      force_refresh:
        draft.researchPreference === "disabled"
          ? false
          : draft.forceResearchRefresh,
      reference_urls:
        draft.reference.sourceKind === "private_person_reference" ||
        draft.researchPreference === "disabled"
          ? []
          : splitReferenceUrls(draft.referenceUrlsText),
      identity_confidence: draft.resolution?.confidence ?? 0,
      identity_ambiguous: !draft.referenceConfirmed && draft.resolution?.status === "ambiguous",
      identity_verified: draft.identityVerified,
      reference_modified: draft.referenceModified,
      verification_fingerprint: draft.verificationFingerprint || null,
    },
    explicit_constraints: explicitConstraints,
  };
}

export function referenceSummary(intent?: PersonaGenerationIntent): string {
  const reference = intent?.reference;
  if (!reference) return "";
  return [
    reference.name,
    reference.work_title ? `《${reference.work_title}》` : "",
    reference.version || "",
  ]
    .filter(Boolean)
    .join(" · ");
}

export function applyIntentResolution(
  sourceDraft: PersonaCreationDraft,
  resolution: PersonaIntentResolution,
): PersonaCreationDraft {
  const needsChoice =
    resolution.status === "ambiguous" || resolution.candidates.length > 1 ||
    (resolution.status === "unknown" && resolution.candidates.length > 0);
  const selected = needsChoice ? undefined : resolution.candidates[0];
  const reference =
    resolution.status === "original"
      ? {
          sourceKind: "original" as const,
          name: "",
          workTitle: "",
          version: "",
          context: "",
        }
      : selected
        ? candidateToEditableReference(selected)
        : {
            sourceKind: "fictional_reference" as const,
            name: "",
            workTitle: "",
            version: "",
            context: "",
          };
  return {
    ...sourceDraft,
    phase: "reviewing",
    resolution,
    reference,
    referenceConfirmed: !needsChoice,
    referenceFocus: resolution.status === "original" ? "" : resolution.reference_focus ?? "",
    expressionLevel: "balanced",
    descriptionOnly: sourceDraft.descriptionOnly === true && reference.sourceKind !== "original" &&
      reference.sourceKind !== "private_person_reference",
    verificationChoice: undefined,
    fidelityLevel: defaultFidelityLevel(reference.sourceKind),
    researchPreference:
      reference.sourceKind === "original" ||
      reference.sourceKind === "private_person_reference" ||
      resolution.status === "unknown"
        ? "disabled"
        : sourceDraft.researchPreference,
    referenceUrlsText: "",
    referenceModified: false,
    identityVerified: false,
    verificationFingerprint: undefined,
    verificationSources: [],
    verificationWarning: undefined,
    discoveryStatus: undefined,
    forceResearchRefresh: false,
    constraintsText: resolution.explicit_constraints.join("\n"),
  };
}

export type EditablePersonaDraft = Omit<CustomPersonaDraft, "slug"> & { slug?: string };

export function createReferenceEditDraft(
  customDraft: EditablePersonaDraft,
  forceResearchRefresh = false,
): PersonaCreationDraft {
  const intent = customDraft.intent;
  const reference = intent?.reference;
  const sourceKind = intent?.source_kind ?? "original";
  const editableReference: EditablePersonaReference =
    sourceKind === "original" || !reference
      ? {
          sourceKind: "original",
          name: "",
          workTitle: "",
          version: "",
          context: "",
        }
      : {
          sourceKind: sourceKind as PersonaReferenceKind,
          name: reference.name,
          aliasesText: reference.aliases?.join("\n"),
          workAliasesText: reference.work_aliases?.join("\n"),
          workTitle: reference.work_title || "",
          version: reference.version || "",
          context: reference.context || "",
        };
  const candidates =
    editableReference.sourceKind === "original"
      ? []
      : [
          {
            candidate_id: "candidate-1",
            source_kind: editableReference.sourceKind,
            name: editableReference.name,
            ...referenceAliases(editableReference),
            work_title: editableReference.workTitle || null,
            version: editableReference.version || null,
            context: editableReference.context || null,
            confidence: 1,
          },
        ];
  return {
    draftId: createStableId(),
    personaId: customDraft.personaId,
    authoringLocale: customDraft.authoringLocale,
    phase: "reviewing",
    description:
      customDraft.originalDescription || customDraft.description,
    resolution: {
      status:
        editableReference.sourceKind === "original"
          ? "original"
          : "resolved",
      candidates,
      selected_candidate_id: candidates[0]?.candidate_id || null,
      confidence: 1,
      requires_confirmation:
        editableReference.sourceKind !== "original",
      explicit_constraints: intent?.explicit_constraints || [],
    },
    reference: editableReference,
    descriptionOnly: intent?.description_only,
    referenceFocus: intent?.reference_focus,
    expressionLevel: intent?.expression_level,
    referenceConfirmed: true,
    fidelityLevel:
      intent?.fidelity_level ||
      defaultFidelityLevel(editableReference.sourceKind),
    researchPreference:
      intent?.research.preference ||
      (editableReference.sourceKind === "original" ||
      editableReference.sourceKind === "private_person_reference"
        ? "disabled"
        : "auto"),
    referenceUrlsText: intent?.research.reference_urls.join("\n") || "",
    referenceModified: false,
    identityVerified: forceResearchRefresh
      ? false
      : intent?.research.identity_verified || false,
    verificationFingerprint: forceResearchRefresh
      ? undefined
      : intent?.research.verification_fingerprint || undefined,
    verificationSources: forceResearchRefresh
      ? []
      : customDraft.referenceDossier?.sources || [],
    discoveryStatus: forceResearchRefresh ? undefined : customDraft.referenceDossier?.discovery_status,
    verificationWarning: forceResearchRefresh
      ? undefined
      : customDraft.referenceDossier?.warning || undefined,
    forceResearchRefresh,
    constraintsText: (intent?.explicit_constraints || []).join("\n"),
    editingPersonaSlug: customDraft.slug,
    revision: (customDraft.revision || 1) + 1,
  };
}

export function updateCreationDescription(
  draft: PersonaCreationDraft,
  description: string,
): PersonaCreationDraft {
  return {
    ...draft,
    phase: "editing",
    description,
    identityVerified: false,
    referenceUrlsText: "",
    verificationChoice: undefined,
    verificationSources: [],
    verificationFingerprint: undefined,
    verificationWarning: undefined,
    discoveryStatus: undefined,
    forceResearchRefresh: false,
    resolution: undefined,
    referenceConfirmed: false,
    generationInput: undefined,
    generationRequestId: undefined,
    generationJobId: undefined,
  };
}

export function defaultFidelityLevel(
  sourceKind: EditablePersonaReference['sourceKind'],
): PersonaFidelityLevel {
  if (sourceKind === 'private_person_reference' || sourceKind === 'public_person_reference') return 'traits';
  return 'natural';
}

export function candidateToEditableReference(
  candidate: PersonaReferenceCandidate,
): EditablePersonaReference {
  return {
    candidateId: candidate.candidate_id,
    sourceKind: candidate.source_kind,
    name: candidate.name,
    aliasesText: candidate.aliases?.join("\n"),
    workAliasesText: candidate.work_aliases?.join("\n"),
    workTitle: candidate.work_title || '',
    version: candidate.version || '',
    context: candidate.context || '',
  };
}
