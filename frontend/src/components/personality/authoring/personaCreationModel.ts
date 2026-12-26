import type { CommunicationLanguage, LanguageCode } from "@/api/modules/config";
import type { PersonaSavePoint } from "@/components/personality/authoring/persistCustomPersona";
import type {
  PersonaFidelityLevel,
  PersonaGenerationIntent,
  PersonaIntentResolution,
  PersonaReferenceDossier,
  PersonaReferenceKind,
  PersonaReferenceSource,
  PersonaResearchPreference,
  PersonalityConfig,
  PersonaReferenceCandidate,
} from "@/api/modules/personas";

export const FAKE_IP_COMPATIBILITY_REQUIRED = "FAKE_IP_COMPATIBILITY_REQUIRED";

export interface CustomPersonaDraft {
  personaId: string;
  slug: string;
  name: string;
  description: string;
  config: PersonalityConfig;
  originalDescription?: string;
  intent?: PersonaGenerationIntent;
  referenceDossier?: PersonaReferenceDossier;
  revision?: number;
  authoringLocale?: LanguageCode;
  saved?: PersonaSavePoint;
}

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

export interface PersonaCreationDraft {
  draftId: string;
  authoringLocale?: LanguageCode;
  personaId: string;
  phase:
    | "editing"
    | "resolving"
    | "reviewing"
    | "verifying"
    | "generating"
    | "failed";
  description: string;
  resolution?: PersonaIntentResolution;
  reference: EditablePersonaReference;
  referenceConfirmed: boolean;
  fidelityLevel: PersonaFidelityLevel;
  researchPreference: PersonaResearchPreference;
  referenceUrlsText: string;
  referenceModified: boolean;
  identityVerified: boolean;
  verificationFingerprint?: string;
  verificationSources: PersonaReferenceSource[];
  verificationWarning?: string;
  forceResearchRefresh: boolean;
  constraintsText: string;
  generationRequestId?: string;
  generationJobId?: string;
  editingPersonaSlug?: string;
  revision: number;
}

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

function expressionLevelForFidelity(
  fidelityLevel: PersonaFidelityLevel,
): PersonaGenerationIntent["expression_level"] {
  if (fidelityLevel === "traits") return "low";
  if (fidelityLevel === "faithful") return "high_contextual";
  return "balanced";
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
      return url.protocol === "http:" || url.protocol === "https:";
    } catch {
      return false;
    }
  });
}

export function canConfirmReference(draft: PersonaCreationDraft): boolean {
  if (!draft.referenceConfirmed) return false;
  if (draft.reference.sourceKind === "original") return true;
  if (!draft.reference.name.trim()) return false;
  if (draft.reference.sourceKind === "private_person_reference") {
    return draft.fidelityLevel === "traits";
  }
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
      work_title: draft.reference.workTitle.trim() || null,
      version: draft.reference.version.trim() || null,
      context: draft.reference.context.trim() || null,
      user_confirmed: true,
    },
    fidelity_level: draft.fidelityLevel,
    expression_level: expressionLevelForFidelity(draft.fidelityLevel),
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
      identity_ambiguous: draft.resolution?.status === "ambiguous",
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
    resolution.status === "ambiguous" || resolution.candidates.length > 1;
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
    fidelityLevel: defaultFidelityLevel(reference.sourceKind),
    researchPreference:
      reference.sourceKind === "original" ||
      reference.sourceKind === "private_person_reference" ||
      (resolution.status === "unknown" && !selected)
        ? "disabled"
        : sourceDraft.researchPreference,
    referenceUrlsText: "",
    referenceModified: false,
    identityVerified: false,
    verificationFingerprint: undefined,
    verificationSources: [],
    verificationWarning: undefined,
    forceResearchRefresh: false,
    constraintsText: resolution.explicit_constraints.join("\n"),
  };
}

export function createReferenceEditDraft(
  customDraft: CustomPersonaDraft,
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
    resolution: undefined,
    referenceConfirmed: false,
    generationRequestId: undefined,
    generationJobId: undefined,
  };
}

export interface EditablePersonaReference {
  sourceKind: 'original' | PersonaReferenceKind;
  name: string;
  workTitle: string;
  version: string;
  context: string;
}

export function defaultFidelityLevel(
  sourceKind: EditablePersonaReference['sourceKind'],
): PersonaFidelityLevel {
  if (sourceKind === 'private_person_reference') return 'traits';
  return 'natural';
}

export function candidateToEditableReference(
  candidate: PersonaReferenceCandidate,
): EditablePersonaReference {
  return {
    sourceKind: candidate.source_kind,
    name: candidate.name,
    workTitle: candidate.work_title || '',
    version: candidate.version || '',
    context: candidate.context || '',
  };
}
