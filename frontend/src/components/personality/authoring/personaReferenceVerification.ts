import { ZodError } from "zod";
import type { LLMConfig } from "@/api/modules/config";
import { personasApi } from "@/api/modules/personas";
import {
  type EditablePersonaReference,
  errorCode,
  FAKE_IP_COMPATIBILITY_REQUIRED,
  referenceAliases,
  splitConstraints,
  splitReferenceUrls,
  type FakeIpCompatibilityRetry,
  type PersonaCreationDraft,
} from "./personaCreationModel";

interface PersonaVerificationMessages {
  compatibilityRequired: string;
  needsReview: string;
  unavailable: string;
  invalidResponse: string;
  faithfulRequired: string;
}

export interface VerifyPersonaReferenceOptions {
  sourceDraft: PersonaCreationDraft;
  llmConfig?: LLMConfig;
  targetLanguage: "Chinese" | "English";
  isActive: () => boolean;
  publishDraft: (draft: PersonaCreationDraft) => void;
  setError: (error: string | null) => void;
  setCompatibilityRetry: (
    retry: FakeIpCompatibilityRetry | null,
  ) => void;
  messages: PersonaVerificationMessages;
}

export async function verifyPersonaReference({
  sourceDraft,
  llmConfig,
  targetLanguage,
  isActive,
  publishDraft,
  setError,
  setCompatibilityRetry,
  messages,
}: VerifyPersonaReferenceOptions): Promise<PersonaCreationDraft | null> {
  if (
    sourceDraft.reference.sourceKind === "original" ||
    sourceDraft.reference.sourceKind === "private_person_reference" ||
    sourceDraft.researchPreference === "disabled" ||
    sourceDraft.verificationChoice === "selected" ||
    sourceDraft.identityVerified
  ) {
    return sourceDraft;
  }
  const verifyingDraft: PersonaCreationDraft = {
    ...sourceDraft,
    phase: "verifying",
    verificationSources: [],
    verificationWarning: undefined,
    discoveryStatus: undefined,
    verificationFingerprint: undefined,
  };
  publishDraft(verifyingDraft);
  setCompatibilityRetry(null);

  const pause = (message: string) => {
    publishDraft({
      ...verifyingDraft, phase: "reviewing", generationRequestId: undefined,
    });
    setError(message);
    return null;
  };

  try {
    const response = await personasApi.verifyReferenceIdentity({
      description: sourceDraft.description,
      reference: {
        source_kind: sourceDraft.reference.sourceKind,
        name: sourceDraft.reference.name.trim(),
        ...referenceAliases(sourceDraft.reference),
        work_title: sourceDraft.reference.workTitle.trim() || null,
        version: sourceDraft.reference.version.trim() || null,
        context: sourceDraft.reference.context.trim() || null,
        user_confirmed: true,
      },
      target_language: targetLanguage,
      reference_urls: splitReferenceUrls(sourceDraft.referenceUrlsText),
      llm_override: llmConfig,
    });
    if (!isActive()) return null;
    const verification = response.data;
    if (!verification) {
      throw new Error("Reference verification returned no result");
    }
    const inspected = {
      ...verifyingDraft,
      phase: "reviewing" as const,
      verificationSources: verification.sources,
      verificationWarning: verification.warning || undefined,
      discoveryStatus: verification.discovery_status,
    };
    const discoveryFailed = inspected.discoveryStatus === "partial" || inspected.discoveryStatus === "unavailable";
    const canonical = verification.canonical_identity;
    const reference: EditablePersonaReference = canonical
      ? {
          sourceKind: canonical.source_kind,
          name: canonical.name,
          workTitle: canonical.work_title || "",
          version: canonical.version || "",
          context: canonical.context || "",
        }
      : sourceDraft.reference;
    const original = sourceDraft.reference;
    const differentIdentity = (["sourceKind", "name", "workTitle", "version"] as const).some(
      (key) => original[key].trim().toLowerCase() !== reference[key].trim().toLowerCase(),
    );
    if (
      differentIdentity ||
      verification.requires_confirmation ||
      verification.status === "ambiguous"
    ) {
      const identities = [
        ...(canonical ? [canonical] : []),
        ...verification.alternatives,
      ];
      if (!identities.length) {
        publishDraft({ ...inspected, generationRequestId: undefined });
        setError(discoveryFailed ? null : messages.needsReview);
        return null;
      }
      const candidates = identities.map((identity, index) => ({
        candidate_id: `verified-candidate-${index + 1}`,
        source_kind: identity.source_kind,
        name: identity.name,
        aliases: identity.aliases,
        work_aliases: identity.work_aliases,
        work_title: identity.work_title || null,
        version: identity.version || null,
        context: identity.context || null,
        confidence: verification.confidence,
      }));
      publishDraft({
        ...inspected,
        generationRequestId: undefined,
        verificationChoice: "offered",
        referenceConfirmed: false,
        resolution: {
          status: candidates.length > 1 ? "ambiguous" : "resolved",
          candidates,
          selected_candidate_id: null,
          confidence: verification.confidence,
          requires_confirmation: true,
          explicit_constraints: splitConstraints(
            sourceDraft.constraintsText,
          ),
        },
        identityVerified: false,
      });
      setError(messages.needsReview);
      return null;
    }
    if (verification.status === "unverified") {
      publishDraft({ ...inspected, generationRequestId: undefined });
      setError(discoveryFailed ? null : sourceDraft.fidelityLevel === "faithful" ? messages.faithfulRequired : messages.unavailable);
      return null;
    }
    const verifiedDraft: PersonaCreationDraft = {
      ...inspected,
      identityVerified: true,
      verificationFingerprint:
        verification.reference_fingerprint || undefined,
    };
    publishDraft(verifiedDraft);
    return verifiedDraft;
  } catch (error) {
    if (!isActive()) return null;
    if (errorCode(error) === FAKE_IP_COMPATIBILITY_REQUIRED) {
      const failedDraft: PersonaCreationDraft = {
        ...verifyingDraft,
        phase: "failed",
        generationRequestId: undefined,
        generationJobId: undefined,
      };
      publishDraft(failedDraft);
      setError(messages.compatibilityRequired);
      setCompatibilityRetry({
        kind: "verification",
        draft: failedDraft,
      });
      return null;
    }
    if (error instanceof ZodError) return pause(messages.invalidResponse);
    return pause(sourceDraft.fidelityLevel === "faithful" ? messages.faithfulRequired : messages.unavailable);
  }
}
