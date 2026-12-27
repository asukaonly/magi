import { act, renderHook, waitFor } from "@testing-library/react";
import { api } from "../api/client";
import { StrictMode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  personasApi,
  type PersonaIntentResolution,
  type PersonalityConfig,
} from "../api/modules/personas";
import { runPersonaGenerationJob } from "@/components/personality/authoring/personaGenerationJob";
import {
  createEmptyCreationDraft,
  personaAuthoringLocale,
  type PersonaCreationDraft,
} from "@/components/personality/authoring/personaCreationModel";
import { usePersonaGenerationController } from "@/components/personality/authoring/usePersonaGenerationController";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { language: "zh-CN" },
  }),
}));

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((next) => {
    resolve = next;
  });
  return { promise, resolve };
}

function generatedConfig(): PersonalityConfig {
  return {
    name: "Sage",
    avatar: "",
    description: "wise mentor",
    appearance_prompt: "",
    identity_core: {
      identity_statement: "a patient mentor",
      values_loved: ["patience"],
      values_rejected: ["haste"],
      attention_biases: [],
    },
    idiolect: {
      sentence_style: "measured",
      vocab_available: [],
      vocab_avoided: [],
      structural_quirks: [],
    },
    registers: { chat: { description: "", behavior: "Listen.", examples: [] } },
    situational_shifts: [],
    closeness_growth: { familiar: "", close: "", turning_point: "" },
    interim_lines: {},
    bootstrap: null,
  };
}

function ambiguousResolution(name: string): {
  success: boolean;
  message: string;
  data: PersonaIntentResolution;
} {
  return {
    success: true,
    message: "ok",
    data: {
      status: "ambiguous",
      candidates: [
        {
          candidate_id: name,
          source_kind: "fictional_reference",
          name,
          work_title: "Example",
          confidence: 0.8,
        },
      ],
      selected_candidate_id: name,
      confidence: 0.8,
      requires_confirmation: true,
      explicit_constraints: [],
    },
  };
}

function controllerOptions(initialCreationDraft: PersonaCreationDraft) {
  return {
    disabled: false,
    locale: "zh" as const,
    initialCreationDraft,
    onGenerated: vi.fn(),
    onEditRequested: vi.fn(),
  };
}

describe("persona generation operation ownership", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("does not let a superseded request unlock or overwrite its replacement", async () => {
    const first = deferred<any>();
    const second = deferred<any>();
    const resolveSpy = vi
      .spyOn(personasApi, "resolveGenerationIntent")
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise);
    const initial = {
      ...createEmptyCreationDraft(),
      description: "old description",
    };
    const { result } = renderHook(() =>
      usePersonaGenerationController(controllerOptions(initial)),
    );

    let firstRun!: Promise<void>;
    act(() => {
      firstRun = result.current.handleResolveOrGenerate();
    });
    expect(resolveSpy).toHaveBeenCalledTimes(1);

    act(() => {
      result.current.editDescription("new description");
    });
    let secondRun!: Promise<void>;
    act(() => {
      secondRun = result.current.handleResolveOrGenerate();
    });
    expect(resolveSpy).toHaveBeenCalledTimes(2);

    await act(async () => {
      first.resolve(ambiguousResolution("old candidate"));
      await firstRun;
    });
    act(() => {
      void result.current.handleResolveOrGenerate();
    });
    expect(resolveSpy).toHaveBeenCalledTimes(2);

    await act(async () => {
      second.resolve(ambiguousResolution("new candidate"));
      await secondRun;
    });
    expect(result.current.creationDraft).toEqual(
      expect.objectContaining({
        description: "new description",
        resolution: expect.objectContaining({
          selected_candidate_id: "new candidate",
        }),
      }),
    );
  });

  it.each([
    ["zh", "en", "zh"], ["en", "zh", "en"], ["auto", "zh", "zh"], ["auto", "en", "en"],
  ] as const)("selects %s against center default %s", (preference, center, expected) => {
    expect(personaAuthoringLocale(preference, center)).toBe(expected);
  });

  it("keeps an inconsistent original decision in review", async () => {
    const reply = ambiguousResolution("Sage");
    vi.spyOn(api, "post").mockResolvedValueOnce({
      ...reply, data: { ...reply.data, status: "original" },
    });
    const generate = vi.spyOn(personasApi, "generateWithProgress");
    const options = controllerOptions({ ...createEmptyCreationDraft(), description: "A mentor" });
    const { result } = renderHook(() => usePersonaGenerationController(options));
    await act(() => result.current.handleResolveOrGenerate());
    expect(result.current.creationDraft?.phase).toBe("reviewing");
    expect(result.current.error).toBe("personaPreview.reference.resolveFailed");
    expect(generate).not.toHaveBeenCalled();
  });

  it.each(["missing fields", "new identity"])("does not generate on a verification with %s", async (scenario) => {
    const reply = ambiguousResolution("Sage");
    const post = vi.spyOn(api, "post");
    post.mockResolvedValueOnce({ ...reply, data: { ...reply.data, status: "resolved" } });
    post.mockResolvedValueOnce({
      success: true, message: "ok",
      data: scenario === "missing fields" ? { status: "verified" } : {
        status: "verified", confidence: 1, requires_confirmation: false, sources: [], alternatives: [],
        canonical_identity: { name: "Other", source_kind: "fictional_reference", work_title: "Example" },
      },
    });
    const generate = vi.spyOn(personasApi, "generateWithProgress");
    const options = controllerOptions({ ...createEmptyCreationDraft(), description: "A mentor" });
    const { result } = renderHook(() => usePersonaGenerationController(options));
    await act(() => result.current.handleResolveOrGenerate());
    expect(result.current.creationDraft?.reference.name).toBe("Sage");
    await act(() => result.current.handleResolveOrGenerate());
    expect(post).toHaveBeenCalledTimes(2);
    expect(result.current.creationDraft?.phase).toBe("reviewing");
    if (scenario === "missing fields") {
      expect(result.current.creationDraft?.reference.name).toBe("Sage");
      expect(result.current.error).toBe("personaPreview.reference.invalidVerification");
    } else {
      expect(result.current.creationDraft?.referenceConfirmed).toBe(false);
      expect(result.current.creationDraft?.resolution?.selected_candidate_id).toBeNull();
      expect(result.current.error).toBe("personaPreview.reference.verificationNeedsReview");
    }
    expect(generate).not.toHaveBeenCalled();
  });

  it("pins intent, verification and generation to the language used when the draft was submitted", async () => {
    const identity = ambiguousResolution("Sage").data;
    const resolve = vi.spyOn(personasApi, "resolveGenerationIntent").mockResolvedValue({
      success: true, message: "ok", data: { ...identity, status: "resolved" },
    });
    const verify = vi.spyOn(personasApi, "verifyReferenceIdentity").mockResolvedValue({
      success: true, message: "ok",
      data: { status: "verified", confidence: 1, requires_confirmation: false, sources: [], alternatives: [] },
    });
    const generate = vi.spyOn(personasApi, "generateWithProgress").mockResolvedValue({
      success: true, message: "ok", data: generatedConfig(),
    });
    const options = controllerOptions({ ...createEmptyCreationDraft(), description: "A mentor" });
    const { result, rerender } = renderHook(
      (locale: "en" | "zh") => usePersonaGenerationController({ ...options, locale }),
      { initialProps: "en" as "en" | "zh" },
    );
    await act(() => result.current.handleResolveOrGenerate());
    expect(resolve.mock.calls[0][0].target_language).toBe("English");
    expect(result.current.creationDraft?.authoringLocale).toBe("en");
    rerender("zh");
    await act(() => result.current.handleResolveOrGenerate());
    expect(verify.mock.calls[0][0].target_language).toBe("English");
    expect(generate.mock.calls[0][0].target_language).toBe("English");
    expect(options.onGenerated).toHaveBeenCalledWith(expect.objectContaining({ authoringLocale: "en" }), undefined);
  });

  it("keeps the edited focus separate from lookup clues and restores the chosen direction", async () => {
    const identity = ambiguousResolution("Sage").data;
    vi.spyOn(personasApi, "resolveGenerationIntent").mockResolvedValue({
      success: true, message: "ok",
      data: { ...identity, status: "resolved", reference_focus: "notices the quiet friend" },
    });
    const verify = vi.spyOn(personasApi, "verifyReferenceIdentity").mockResolvedValue({
      success: true, message: "ok",
      data: { status: "verified", confidence: 1, requires_confirmation: false, sources: [], alternatives: [] },
    });
    const generate = vi.spyOn(personasApi, "generateWithProgress").mockResolvedValue({
      success: true, message: "ok", data: generatedConfig(),
    });
    const options = controllerOptions({
      ...createEmptyCreationDraft(), description: "I like how Sage notices the quiet friend.",
    });
    const { result } = renderHook(() => usePersonaGenerationController(options));
    await act(() => result.current.handleResolveOrGenerate());
    expect(result.current.creationDraft).toMatchObject({
      fidelityLevel: "natural", expressionLevel: "balanced", referenceFocus: "notices the quiet friend",
    });
    act(() => result.current.updateResearchPreference("disabled", true));
    expect(result.current.creationDraft?.fidelityLevel).toBe("natural");
    act(() => result.current.updateFidelityLevel("faithful"));
    await act(() => result.current.handleResolveOrGenerate());
    expect(generate).not.toHaveBeenCalled();
    expect(verify).not.toHaveBeenCalled();
    act(() => result.current.updateFidelityLevel("traits"));
    act(() => result.current.updateExpressionLevel("low"));
    act(() => result.current.updateReferenceFocus("leaves room for pauses"));
    act(() => result.current.updateResearchPreference("auto"));
    await act(() => result.current.handleResolveOrGenerate());
    expect(verify.mock.calls[0][0].reference).not.toHaveProperty("reference_focus");
    expect(verify.mock.calls[0][0].reference.context).toBeNull();
    expect(generate.mock.calls[0][0].intent).toMatchObject({
      reference_focus: "leaves room for pauses", fidelity_level: "traits", expression_level: "low",
    });
  });

  it("requires review instead of resuming an unconfirmed reference", async () => {
    const generate = vi.spyOn(personasApi, "generateWithProgress");
    const verify = vi.spyOn(personasApi, "verifyReferenceIdentity");
    const initial: PersonaCreationDraft = {
      ...createEmptyCreationDraft(),
      phase: "generating", description: "A name", generationRequestId: "pending",
      referenceConfirmed: false, resolution: ambiguousResolution("A name").data,
    };
    const { result } = renderHook(() => usePersonaGenerationController(controllerOptions(initial)));
    await waitFor(() => expect(result.current.creationDraft?.phase).toBe("reviewing"));
    expect(result.current.creationDraft?.generationRequestId).toBeUndefined();
    expect(generate).not.toHaveBeenCalled();
    expect(verify).not.toHaveBeenCalled();
  });

  it("resumes a restored start request with the same request id", async () => {
    const generationSpy = vi
      .spyOn(personasApi, "generateWithProgress")
      .mockResolvedValue({
        success: true,
        message: "ok",
        data: generatedConfig(),
        stages: [],
      });
    const restored: PersonaCreationDraft = {
      ...createEmptyCreationDraft(),
      phase: "generating",
      description: "restored request",
      authoringLocale: "en",
      referenceConfirmed: true,
      generationRequestId: "request-stable",
    };

    renderHook(
      () => usePersonaGenerationController(controllerOptions(restored)),
      { wrapper: StrictMode },
    );

    await waitFor(() => expect(generationSpy).toHaveBeenCalledTimes(1));
    expect(generationSpy.mock.calls[0][0].request_id).toBe(
      "request-stable",
    );
    expect(generationSpy.mock.calls[0][2]).toBeUndefined();
    expect(generationSpy.mock.calls[0][0].target_language).toBe("English");
  });
});

describe("persona generation failure identity", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  const runOptions = (
    sourceDraft: PersonaCreationDraft,
    publishDraft: (draft: PersonaCreationDraft | null) => void,
  ) => ({
    sourceDraft,
    intent: {
      source_kind: "original" as const,
      reference: null,
      fidelity_level: "natural" as const,
      expression_level: "balanced" as const,
      research: {
        preference: "disabled" as const,
        force_refresh: false,
        reference_urls: [],
        identity_confidence: 1,
        identity_ambiguous: false,
        identity_verified: false,
        reference_modified: false,
        verification_fingerprint: null,
      },
      explicit_constraints: [],
    },
    disabled: false,
    targetLanguage: "Chinese" as const,
    isActive: () => true,
    publishDraft,
    setStages: vi.fn(),
    setError: vi.fn(),
    setCompatibilityRetry: vi.fn(),
    onGenerated: vi.fn(),
    messages: {
      compatibilityRequired: "compatibility",
      timedOut: "timed out",
      unavailable: "unavailable",
      unknownFailure: "unknown",
      incomplete: "incomplete",
    },
  });

  it("keeps an incomplete result out of the picker and allows a fresh attempt", async () => {
    const options = runOptions({ ...createEmptyCreationDraft(), description: "My notes" }, vi.fn());
    const draft = generatedConfig();
    draft.identity_core.values_loved = [" "];
    vi.spyOn(personasApi, "generateWithProgress").mockResolvedValue({
      success: true, message: "ok", data: draft, stages: [],
    });
    await runPersonaGenerationJob(options);
    expect(options.onGenerated).not.toHaveBeenCalled();
    expect(options.setError).toHaveBeenLastCalledWith("incomplete");
    expect(options.publishDraft).toHaveBeenLastCalledWith(expect.objectContaining({
      phase: "failed", description: "My notes", generationRequestId: undefined, generationJobId: undefined,
    }));
  });

  it.each([true, false])("resumes the same submitted form after a lost start response (prefilled=%s)", async (prefilled) => {
    const launch = vi.spyOn(personasApi, "generateWithProgress").mockRejectedValue(new Error("Offline"));
    const options = controllerOptions({
      ...createEmptyCreationDraft(), phase: "reviewing", description: "My persona", referenceConfirmed: true,
    });
    const initial = prefilled ? generatedConfig() : undefined;
    const { result, rerender } = renderHook(
      (currentConfig: PersonalityConfig | undefined) => usePersonaGenerationController({ ...options, currentConfig }),
      { initialProps: initial },
    );
    await act(() => result.current.handleResolveOrGenerate());
    rerender({ ...generatedConfig(), name: "Edited after timeout" });
    await act(() => result.current.handleResolveOrGenerate());
    expect(launch).toHaveBeenCalledTimes(2);
    const request = launch.mock.calls[0][0];
    expect(request.current_config).toEqual(initial);
    if (!prefilled) expect(request).not.toHaveProperty("current_config");
    expect(launch.mock.calls[1][0]).toEqual(request);
    act(() => result.current.editDescription("Something fresh"));
    expect(result.current.creationDraft?.generationInput).toBeUndefined();
    expect(result.current.creationDraft?.generationRequestId).toBeUndefined();
  });

  it("preserves request and job ids when the outcome is unknown", async () => {
    vi.spyOn(personasApi, "generateWithProgress").mockRejectedValue(
      Object.assign(new Error("network unavailable"), {
        terminal: false,
        generationJobId: "job-stable",
      }),
    );
    const drafts: Array<PersonaCreationDraft | null> = [];
    const sourceDraft: PersonaCreationDraft = {
      ...createEmptyCreationDraft(),
      phase: "reviewing",
      description: "retryable",
      referenceConfirmed: true,
      generationRequestId: "request-stable",
    };

    await runPersonaGenerationJob(
      runOptions(sourceDraft, (draft) => drafts.push(draft)),
    );

    expect(drafts[drafts.length - 1]).toEqual(
      expect.objectContaining({
        phase: "failed",
        generationRequestId: "request-stable",
        generationJobId: "job-stable",
      }),
    );
  });

  it("clears request and job ids only after an explicit terminal failure", async () => {
    vi.spyOn(personasApi, "generateWithProgress").mockRejectedValue(
      Object.assign(new Error("generation failed"), {
        terminal: true,
        generationJobId: "job-terminal",
      }),
    );
    const drafts: Array<PersonaCreationDraft | null> = [];
    const sourceDraft: PersonaCreationDraft = {
      ...createEmptyCreationDraft(),
      phase: "reviewing",
      description: "terminal",
      referenceConfirmed: true,
      generationRequestId: "request-terminal",
      generationJobId: "job-terminal",
    };

    await runPersonaGenerationJob(
      runOptions(sourceDraft, (draft) => drafts.push(draft)),
    );

    expect(drafts[drafts.length - 1]).toEqual(
      expect.objectContaining({
        phase: "failed",
        generationRequestId: undefined,
        generationJobId: undefined,
      }),
    );
  });
});
