import { useCallback, type MutableRefObject } from "react";
import type {
  PersonaFidelityLevel,
  PersonaExpressionLevel,
  PersonaResearchPreference,
} from "@/api/modules/personas";
import {
  applyIntentResolution,
  defaultFidelityLevel,
  type EditablePersonaReference,
  createEmptyCreationDraft,
  createReferenceEditDraft,
  generationInProgress,
  updateCreationDescription,
  type CustomPersonaDraft,
  type EditablePersonaDraft,
  type FreeformDraft,
  type PersonaCreationDraft,
} from "./personaCreationModel";

interface UsePersonaCreationDraftEditorOptions {
  creationDraftRef: MutableRefObject<PersonaCreationDraft | null>;
  supersedeOperation: () => number;
  publishDraft: (draft: PersonaCreationDraft | null) => void;
  resetFeedback: (descriptionExpanded?: boolean) => void;
  onEditRequested?: () => void;
}

export function usePersonaCreationDraftEditor({
  creationDraftRef,
  supersedeOperation,
  publishDraft,
  resetFeedback,
  onEditRequested,
}: UsePersonaCreationDraftEditorOptions) {
  const updateDraft = useCallback(
    (draft: PersonaCreationDraft) => {
      supersedeOperation();
      resetFeedback();
      publishDraft({
        ...draft,
        phase: "reviewing",
        generationInput: undefined,
        generationRequestId: undefined,
        generationJobId: undefined,
      });
    },
    [publishDraft, resetFeedback, supersedeOperation],
  );

  const editCustomReference = useCallback(
    (customDraft: EditablePersonaDraft, forceResearchRefresh = false) => {
      supersedeOperation();
      const draft = createReferenceEditDraft(customDraft, forceResearchRefresh);
      publishDraft(customDraft.intent?.reference ? draft : applyIntentResolution(draft, {
        status: "unknown", candidates: [], selected_candidate_id: null, requires_confirmation: true,
        explicit_constraints: customDraft.intent?.explicit_constraints ?? [], confidence: 0,
      }));
      resetFeedback(false);
      onEditRequested?.();
    },
    [
      onEditRequested,
      publishDraft,
      resetFeedback,
      supersedeOperation,
    ],
  );

  const startNewCreation = useCallback(() => {
    supersedeOperation();
    if (!creationDraftRef.current) {
      publishDraft(createEmptyCreationDraft());
    }
    resetFeedback(true);
    onEditRequested?.();
  }, [
    creationDraftRef,
    onEditRequested,
    publishDraft,
    resetFeedback,
    supersedeOperation,
  ]);

  const cancelCreation = useCallback(() => {
    supersedeOperation();
    publishDraft(null);
    resetFeedback();
  }, [publishDraft, resetFeedback, supersedeOperation]);

  const updateFreeform = useCallback(
    (freeform: FreeformDraft, source?: CustomPersonaDraft) => {
      const current = creationDraftRef.current;
      if (generationInProgress(current?.phase)) return;
      if (source) {
        supersedeOperation();
        resetFeedback();
        publishDraft({
          ...createEmptyCreationDraft(),
          personaId: source.personaId,
          authoringLocale: source.authoringLocale,
          editingPersonaSlug: source.slug,
          revision: (source.revision ?? 1) + 1,
          freeform,
        });
        onEditRequested?.();
      } else {
        publishDraft({ ...(current ?? createEmptyCreationDraft()), freeform });
      }
    },
    [creationDraftRef, onEditRequested, publishDraft, resetFeedback, supersedeOperation],
  );

  const editDescription = useCallback(
    (description: string) => {
      supersedeOperation();
      const currentDraft =
        creationDraftRef.current ?? createEmptyCreationDraft();
      publishDraft(updateCreationDescription(currentDraft, description));
      resetFeedback(true);
    },
    [
      creationDraftRef,
      publishDraft,
      resetFeedback,
      supersedeOperation,
    ],
  );

  const chooseManualSource = useCallback(
    (status: "original" | "unknown") => {
      const current = creationDraftRef.current;
      if (!current?.description.trim()) return;
      updateDraft(applyIntentResolution(current, {
        status,
        candidates: [],
        selected_candidate_id: null,
        requires_confirmation: status !== "original",
        explicit_constraints: [],
        confidence: 0,
      }));
      resetFeedback(status === "original");
    },
    [creationDraftRef, resetFeedback, updateDraft],
  );

  const updateReference = useCallback(
    (reference: EditablePersonaReference) => {
      const current = creationDraftRef.current;
      if (!current) return;
      const previous = current.reference;
      const sameIdentity = (["sourceKind", "name", "workTitle", "version", "context"] as const)
        .every((key) => previous[key].trim() === reference[key].trim());
      // Only an explicit choice of an offered identity resolves the precheck.
      const picked = current.verificationChoice && current.resolution?.candidates.some(
        (entry) => entry.candidate_id === reference.candidateId &&
          entry.source_kind === reference.sourceKind && entry.name === reference.name &&
          (entry.work_title || "") === reference.workTitle && (entry.version || "") === reference.version &&
          (entry.context || "") === reference.context &&
          (entry.aliases?.join("\n") || "") === (reference.aliasesText || "") &&
          (entry.work_aliases?.join("\n") || "") === (reference.workAliasesText || ""),
      );
      const unsearchable = reference.sourceKind === "original" || reference.sourceKind === "private_person_reference";
      updateDraft({
        ...current,
        reference,
        verificationChoice: picked ? "selected" : undefined,
        referenceFocus: reference.sourceKind === "original" ? undefined : current.referenceFocus,
        descriptionOnly: !unsearchable && current.descriptionOnly,
        forceResearchRefresh: sameIdentity && current.forceResearchRefresh,
        referenceConfirmed: true,
        referenceModified: true,
        identityVerified: false,
        verificationFingerprint: undefined,
        verificationSources: [],
        verificationWarning: undefined,
        discoveryStatus: undefined,
        fidelityLevel:
          reference.sourceKind === current.reference.sourceKind
            ? current.fidelityLevel
            : defaultFidelityLevel(reference.sourceKind),
        researchPreference: unsearchable ? "disabled" : current.researchPreference,
        referenceUrlsText: unsearchable || !sameIdentity ? "" : current.referenceUrlsText,
      });
    },
    [creationDraftRef, updateDraft],
  );

  const updateFidelityLevel = useCallback(
    (fidelityLevel: PersonaFidelityLevel) => {
      const current = creationDraftRef.current;
      if (!current) return;
      updateDraft({
        ...current,
        fidelityLevel,
      });
    },
    [creationDraftRef, updateDraft],
  );

  const updateExpressionLevel = useCallback(
    (expressionLevel: PersonaExpressionLevel) => {
      const current = creationDraftRef.current;
      if (current) updateDraft({ ...current, expressionLevel });
    },
    [creationDraftRef, updateDraft],
  );

  const updateReferenceFocus = useCallback(
    (referenceFocus: string) => {
      const current = creationDraftRef.current;
      if (current) updateDraft({ ...current, referenceFocus });
    },
    [creationDraftRef, updateDraft],
  );

  const updateConstraintsText = useCallback(
    (constraintsText: string) => {
      const current = creationDraftRef.current;
      if (!current) return;
      updateDraft({ ...current, constraintsText });
    },
    [creationDraftRef, updateDraft],
  );

  const updateResearchPreference = useCallback(
    (researchPreference: PersonaResearchPreference, descriptionOnly = false) => {
      const current = creationDraftRef.current;
      if (!current) return;
      updateDraft({
        ...current,
        researchPreference,
        descriptionOnly,
        referenceUrlsText: researchPreference === "disabled" ? "" : current.referenceUrlsText,
        verificationChoice: undefined,
        forceResearchRefresh: false,
        identityVerified: false,
        verificationFingerprint: undefined,
        verificationSources: [],
        verificationWarning: undefined,
        discoveryStatus: undefined,
      });
    },
    [creationDraftRef, updateDraft],
  );

  const updateReferenceUrlsText = useCallback(
    (referenceUrlsText: string) => {
      const current = creationDraftRef.current;
      if (!current) return;
      updateDraft({
        ...current,
        referenceUrlsText,
        verificationChoice: undefined,
        identityVerified: false,
        verificationFingerprint: undefined,
        verificationSources: [],
        verificationWarning: undefined,
        discoveryStatus: undefined,
      });
    },
    [creationDraftRef, updateDraft],
  );

  return {
    updateDraft,
    editCustomReference,
    startNewCreation,
    cancelCreation,
    updateFreeform,
    editDescription,
    chooseManualSource,
    updateReference,
    updateFidelityLevel,
    updateExpressionLevel,
    updateReferenceFocus,
    updateConstraintsText,
    updateResearchPreference,
    updateReferenceUrlsText,
  };
}
