import { isFreeform, isReadyPersonaConfig } from "@/utils/personaValidation";
import type { LLMConfig } from "@/api/modules/config";
import {
  personasApi,
  type PersonaGenerationIntent,
  type PersonalityConfig,
  type PersonaGenerationStage,
} from "@/api/modules/personas";
import {
  createStableId,
  errorCode,
  FAKE_IP_COMPATIBILITY_REQUIRED,
  type GeneratedPersonaDraft,
  type FakeIpCompatibilityRetry,
  type PersonaCreationDraft,
} from "./personaCreationModel";

interface PersonaGenerationMessages {
  compatibilityRequired: string;
  timedOut: string;
  unavailable: string;
  incomplete: string;
  unknownFailure: string;
  referenceFailures?: ReadonlyMap<string, string>;
}

function generationFailureMetadata(error: unknown): {
  terminal: boolean;
  jobId?: string;
} {
  if (!error || typeof error !== "object") {
    return { terminal: false };
  }
  const terminal =
    "terminal" in error && (error as { terminal?: unknown }).terminal === true;
  const jobId =
    "generationJobId" in error
      ? (error as { generationJobId?: unknown }).generationJobId
      : undefined;
  return {
    terminal,
    jobId: typeof jobId === "string" ? jobId : undefined,
  };
}

export interface RunPersonaGenerationJobOptions {
  sourceDraft: PersonaCreationDraft;
  intent: PersonaGenerationIntent;
  existingJobId?: string;
  disabled: boolean;
  llmConfig?: LLMConfig;
  currentConfig?: PersonalityConfig;
  targetLanguage: "Chinese" | "English";
  isActive: () => boolean;
  publishDraft: (draft: PersonaCreationDraft | null) => void;
  setStages: (stages: PersonaGenerationStage[]) => void;
  setError: (error: string | null) => void;
  setCompatibilityRetry: (
    retry: FakeIpCompatibilityRetry | null,
  ) => void;
  onGenerated: (draft: GeneratedPersonaDraft, editingSlug?: string) => void;
  messages: PersonaGenerationMessages;
}

export async function runPersonaGenerationJob({
  sourceDraft,
  intent,
  existingJobId,
  disabled,
  currentConfig,
  llmConfig,
  targetLanguage,
  isActive,
  publishDraft,
  setStages,
  setError,
  setCompatibilityRetry,
  onGenerated,
  messages,
}: RunPersonaGenerationJobOptions): Promise<void> {
  const description = sourceDraft.description.trim();
  if (disabled || !description || !isActive()) return;

  let workingDraft: PersonaCreationDraft = {
    ...sourceDraft,
    authoringLocale: targetLanguage === "Chinese" ? "zh" : "en",
    phase: "generating",
    // Null means this exact request had no draft input, even after later local edits.
    generationInput: sourceDraft.generationInput === undefined ? currentConfig ?? null : sourceDraft.generationInput,
    generationRequestId: existingJobId
      ? sourceDraft.generationRequestId
      : sourceDraft.generationRequestId || createStableId(),
    generationJobId: existingJobId || sourceDraft.generationJobId,
  };
  publishDraft(workingDraft);
  setError(null);
  setCompatibilityRetry(null);
  setStages([]);

  try {
    if (workingDraft.generationInput && isFreeform(workingDraft.generationInput)) {
      throw Object.assign(new Error(messages.incomplete), { terminal: true, code: "PERSONA_INCOMPLETE_DRAFT" });
    }
    const response = await personasApi.generateWithProgress(
      {
        description,
        ...(workingDraft.generationInput ? { current_config: workingDraft.generationInput } : {}),
        target_language: targetLanguage,
        llm_override: llmConfig,
        draft_id: workingDraft.draftId,
        request_id: workingDraft.generationRequestId,
        intent,
      },
      (snapshot) => {
        if (!isActive()) return;
        setStages(snapshot.stages ?? []);
        if (
          snapshot.job_id &&
          workingDraft.generationJobId !== snapshot.job_id
        ) {
          workingDraft = {
            ...workingDraft,
            generationJobId: snapshot.job_id,
          };
          publishDraft(workingDraft);
        }
      },
      existingJobId,
    );
    if (!isActive()) return;
    const config = response.data;
    if (!response.success || !isReadyPersonaConfig(config) || isFreeform(config)) {
      throw Object.assign(new Error(messages.incomplete), { terminal: true, code: "PERSONA_INCOMPLETE_DRAFT" });
    }
    const generatedDraft: GeneratedPersonaDraft = {
      personaId: workingDraft.personaId,
      name: config.name || description,
      description: config.description || description,
      config,
      originalDescription: description,
      intent,
      referenceDossier: response.reference_dossier ?? undefined,
      revision: workingDraft.revision,
      authoringLocale: targetLanguage === "Chinese" ? "zh" : "en",
    };
    onGenerated(generatedDraft, workingDraft.editingPersonaSlug);
    publishDraft(null);
  } catch (error) {
    if (!isActive()) return;
    const message = (error as Error).message;
    const failure = generationFailureMetadata(error);
    const failedDraft: PersonaCreationDraft = {
      ...workingDraft,
      phase: "failed",
      generationInput: failure.terminal ? undefined : workingDraft.generationInput,
      generationRequestId: failure.terminal
        ? undefined
        : workingDraft.generationRequestId,
      generationJobId: failure.terminal
        ? undefined
        : failure.jobId || workingDraft.generationJobId,
    };
    const code = errorCode(error);
    const referenceFailure = code && messages.referenceFailures?.get(code);
    if (referenceFailure) {
      setError(referenceFailure);
      publishDraft({
        ...failedDraft, generationInput: undefined, generationRequestId: undefined, generationJobId: undefined,
        identityVerified: false, verificationChoice: undefined, verificationFingerprint: undefined,
        verificationSources: [], verificationWarning: undefined, discoveryStatus: undefined,
      });
      return;
    }
    if (code === "PERSONA_JOB_UNAVAILABLE") {
      setError(messages.unavailable);
    } else if (code === "PERSONA_INCOMPLETE_DRAFT") {
      setError(messages.incomplete);
    } else if (code === FAKE_IP_COMPATIBILITY_REQUIRED) {
      setError(messages.compatibilityRequired);
      setCompatibilityRetry({
        kind: "generation",
        draft: failedDraft,
        intent,
      });
    } else {
      setError(
        message === "Personality generation timed out"
          ? messages.timedOut
          : message || messages.unknownFailure,
      );
    }
    publishDraft(failedDraft);
  }
}
