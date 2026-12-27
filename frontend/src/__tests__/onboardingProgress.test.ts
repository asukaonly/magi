import { DEFAULT_PERSONALITY_CONFIG } from "@/api/modules/personas";
import { createEmptyCreationDraft } from "@/components/personality/authoring/personaCreationModel";
import { createFreeformPersona } from "@/components/personality/authoring/freeform";
import { centerStorageKey } from '@/runtime/center-storage';
import { describe, expect, it } from "vitest";
import { DEFAULT_SYSTEM_CONFIG } from "../api/modules/config";
import {
  DEFAULT_FIRST_CONTEXT_PROGRESS,
  restoreOnboardingProgress,
  serializeOnboardingProgress,
} from "../components/onboarding/onboardingProgress";
import {
  clearOnboardingContentState,
  sanitizeStoredOnboardingProgress,
} from "../components/onboarding/onboardingStorage";

describe("onboarding progress restoration", () => {
  it("restores an unsaved conversation choice only against its original center revision", () => {
    const current = { ...DEFAULT_SYSTEM_CONFIG, revision: "a".repeat(64) };
    const progress = restoreOnboardingProgress(null, structuredClone(current), null);
    progress.values.preferences.communication_language = "zh";
    progress.seedSlug = "qihao_en";
    const saved = sanitizeStoredOnboardingProgress(serializeOnboardingProgress(progress));
    const restored = restoreOnboardingProgress(saved, current, "en");
    expect(restored.values.preferences).toMatchObject({ language: "en", communication_language: "zh" });
    expect(restored.seedSlug).toBe("qihao");
    const newer = { ...current, revision: "c".repeat(64) };
    expect(restoreOnboardingProgress(saved, newer, "en").values.preferences.communication_language).toBe("auto");
    const malformed = saved?.replace('"communication_language":"zh"', '"communication_language":"unexpected"');
    expect(restoreOnboardingProgress(malformed ?? null, current, "en").values.preferences.communication_language).toBe("auto");
  });


  it("removes onboarding-authored content while preserving setup progress", () => {
    window.localStorage.setItem(centerStorageKey("magi_onboarding_state"), JSON.stringify({
      version: 1,
      current: 3,
      values: { preferences: { language: "zh" } },
      seedSlug: "ember",
      customPersonas: [{ slug: "private-persona", description: "private" }],
      personaCreationDraft: { description: "unfinished private draft" },
      personaPreviewRoute: "create",
      firstContextPluginIds: ["chrome-history"],
      firstContextCountsByPluginId: { "chrome-history": 42 },
      firstContextConnectionIdsByPluginId: { "chrome-history": "private-connection" },
      firstContextProgress: {
        route: "story",
        questionId: "easy_topic",
        seenQuestionIds: ["preferred_name", "easy_topic"],
        draft: "private first-context answer",
        sessionCreationKey: "creation-secret",
        sessionId: "session-secret",
        turnId: "turn-secret",
        messageId: "message-secret",
        historyImportJobId: "import-secret",
        historyPreparedCount: 42,
        submitted: true,
        sendUncertain: true,
      },
    }));

    expect(clearOnboardingContentState()).toBe(true);

    const stored = JSON.parse(
      window.localStorage.getItem(centerStorageKey("magi_onboarding_state")) || "{}",
    );
    expect(stored).toMatchObject({
      version: 1,
      current: 3,
      values: { preferences: { language: "zh" } },
      seedSlug: "ember",
      firstContextPluginIds: ["chrome-history"],
      firstContextCountsByPluginId: {},
      firstContextConnectionIdsByPluginId: {},
      customPersonas: [],
      personaCreationDraft: null,
      personaPreviewRoute: "picker",
      firstContextProgress: {
        route: "story",
        questionId: "easy_topic",
        seenQuestionIds: ["preferred_name", "easy_topic"],
        draft: "",
        sessionCreationKey: null,
        sessionId: null,
        turnId: null,
        messageId: null,
        historyImportJobId: null,
        historyPreparedCount: 0,
        submitted: false,
        sendUncertain: false,
      },
    });
    expect(JSON.stringify(stored)).not.toContain("private");
    expect(JSON.stringify(stored)).not.toContain("secret");
  });

  it("falls back safely for invalid JSON", () => {
    const restored = restoreOnboardingProgress(
      "{not-json",
      DEFAULT_SYSTEM_CONFIG,
      null,
    );

    expect(restored).toEqual(
      expect.objectContaining({
        version: 1,
        current: 1,
        seedSlug: null,
        customPersonas: [],
        personaPreviewRoute: "picker",
        firstContextProgress: DEFAULT_FIRST_CONTEXT_PROGRESS,
      }),
    );
  });

  it("rejects snapshots from an unsupported version", () => {
    const restored = restoreOnboardingProgress(
      JSON.stringify({
        version: 2,
        current: 3,
        values: DEFAULT_SYSTEM_CONFIG,
        seedSlug: "ember",
      }),
      DEFAULT_SYSTEM_CONFIG,
      null,
    );

    expect(restored.current).toBe(1);
    expect(restored.seedSlug).toBeNull();
  });

  it("sanitizes malformed first-context fields", () => {
    const restored = restoreOnboardingProgress(
      JSON.stringify({
        version: 1,
        current: 3,
        values: DEFAULT_SYSTEM_CONFIG,
        firstContextConnectionIdsByPluginId: { valid: " connection ", invalid: 4 },
        firstContextCountsByPluginId: {
          valid: 3,
          nullable: null,
          invalid: "4",
        },
        firstContextProgress: {
          route: "invalid",
          questionId: "unknown",
          seenQuestionIds: ["unknown", "easy_topic", 7],
          draft: 42,
          sessionCreationKey: " ",
          sessionId: "orphan-session",
          turnId: "turn-1",
          messageId: 9,
          historyImportJobId: " ",
          historyPreparedCount: "200",
          submitted: true,
          sendUncertain: true,
        },
      }),
      DEFAULT_SYSTEM_CONFIG,
      null,
    );

    expect(restored.firstContextConnectionIdsByPluginId).toEqual({ valid: "connection" });
    expect(restored.firstContextCountsByPluginId).toEqual({
      valid: 3,
      nullable: null,
    });
    expect(restored.firstContextProgress).toEqual({
      ...DEFAULT_FIRST_CONTEXT_PROGRESS,
      seenQuestionIds: ["easy_topic", "preferred_name"],
      turnId: "turn-1",
    });
  });

  it("retains the original admission condition only for an uncertain turn", () => {
    const pending = { revision: "c".repeat(64), persona_id: "test-persona" };
    const restore = (admission: unknown, sendUncertain = true) => restoreOnboardingProgress(
      JSON.stringify({
        version: 1, current: 3, values: DEFAULT_SYSTEM_CONFIG,
        firstContextProgress: {
          sessionCreationKey: "key", sessionId: "s", turnId: "t", admission, sendUncertain,
        },
      }),
      DEFAULT_SYSTEM_CONFIG,
      null,
    ).firstContextProgress;
    expect(restore(pending).admission).toEqual(pending);
    expect(restore({ ...pending, revision: "invalid" }).admission).toBeUndefined();
    expect(restore(pending, false).admission).toBeUndefined();
  });

  it("returns to model setup while retaining persona and first-context work", () => {
    const customPersona = {
      personaId: "11111111-1111-4111-8111-111111111111",
      slug: "custom-1",
      name: "Custom",
      description: "Custom persona",
      config: DEFAULT_PERSONALITY_CONFIG,
      authoringLocale: "en",
      saved: { revision: 1, updatedAt: 3 },
    };
    const creationDraft = {
      ...createEmptyCreationDraft(),
      authoringLocale: "zh",
      researchPreference: "disabled",
      description: "unfinished",
    };
    const firstContextProgress = {
      route: "history",
      questionId: "easy_topic",
      seenQuestionIds: ["preferred_name", "easy_topic"],
      draft: "retained answer",
      sessionCreationKey: "first-context-key",
      sessionId: "session-1",
      turnId: "turn-1",
      messageId: null,
      historyImportJobId: "him-retained",
      historyPreparedCount: 200,
      submitted: false,
      sendUncertain: false,
    };

    const restored = restoreOnboardingProgress(
      JSON.stringify({
        version: 1,
        current: 3,
        values: DEFAULT_SYSTEM_CONFIG,
        seedSlug: "custom-1",
        customPersonas: [customPersona],
        personaCreationDraft: creationDraft,
        personaPreviewRoute: "chat",
        firstContextPluginIds: ["chrome-history"],
        firstContextCountsByPluginId: { "chrome-history": 42 },
        firstContextProgress,
      }),
      DEFAULT_SYSTEM_CONFIG,
      null,
    );

    expect(restored.current).toBe(1);
    expect(restored.seedSlug).toBe("custom-1");
    expect(restored.customPersonas).toEqual([customPersona]);
    expect(restored.personaCreationDraft).toEqual(creationDraft);
    expect(restored.personaPreviewRoute).toBe("chat");
    expect(restored.firstContextPluginIds).toEqual(["chrome-history"]);
    expect(restored.firstContextCountsByPluginId).toEqual({
      "chrome-history": 42,
    });
    expect(restored.firstContextProgress).toEqual(firstContextProgress);
  });

  it("drops malformed persona data without discarding other onboarding work", () => {
    const saved = {
      version: 1, current: 2, values: DEFAULT_SYSTEM_CONFIG, seedSlug: "qihao",
      customPersonas: [{ personaId: "broken", config: {} }],
      personaCreationDraft: { ...createEmptyCreationDraft(), phase: "generating", researchPreference: "invalid" },
    };
    const restored = restoreOnboardingProgress(JSON.stringify(saved), DEFAULT_SYSTEM_CONFIG, null);
    expect(restored.customPersonas).toEqual([]);
    expect(restored.personaCreationDraft).toBeNull();
    expect(restored.seedSlug).toBe("qihao");
  });

  it("restores a handwritten edit separately from its accepted draft and rejects a conflicting job", () => {
    const state = restoreOnboardingProgress(null, DEFAULT_SYSTEM_CONFIG, null);
    const created = createEmptyCreationDraft();
    const slug = `onboarding-custom-${created.personaId}`;
    const config = createFreeformPersona("青", "安静。\n善于倾听。");
    state.customPersonas = [{
      slug, personaId: created.personaId, config, name: config.name,
      description: "", revision: 1, saved: { updatedAt: 14, revision: 1 },
    }];
    state.personaPreviewRoute = "create";
    state.personaCreationDraft = {
      ...created, editingPersonaSlug: slug, revision: 2,
      freeform: { active: true, name: "青", text: "安静。\n善于倾听。  \n不打断对方。" },
    };
    const restored = restoreOnboardingProgress(
      sanitizeStoredOnboardingProgress(serializeOnboardingProgress(state)), DEFAULT_SYSTEM_CONFIG, null,
    );
    expect(restored.personaCreationDraft).toEqual(state.personaCreationDraft);
    expect(restored.customPersonas).toEqual(state.customPersonas);
    expect(restored.personaPreviewRoute).toBe("create");
    state.personaCreationDraft.phase = "generating";
    state.personaCreationDraft.generationJobId = "conflicting-job";
    const conflicting = restoreOnboardingProgress(serializeOnboardingProgress(state), DEFAULT_SYSTEM_CONFIG, null);
    expect(conflicting.personaCreationDraft).toBeNull();
    expect(conflicting.customPersonas).toEqual(state.customPersonas);
  });

  it("keeps a retained draft inactive when no persona subview was saved", () => {
    const creationDraft = {
      ...createEmptyCreationDraft(),
      authoringLocale: "zh",
      researchPreference: "disabled",
      description: "unfinished",
    };

    const restored = restoreOnboardingProgress(
      JSON.stringify({
        version: 1,
        current: 2,
        values: DEFAULT_SYSTEM_CONFIG,
        seedSlug: "ember",
        personaCreationDraft: creationDraft,
      }),
      DEFAULT_SYSTEM_CONFIG,
      null,
    );

    expect(restored.personaCreationDraft).toEqual(creationDraft);
    expect(restored.personaPreviewRoute).toBe("picker");
  });

  it("keeps credentials server-owned and removes legacy secrets from the browser snapshot", () => {
    const backendConfig = structuredClone(DEFAULT_SYSTEM_CONFIG);
    backendConfig.llm.providers.openai = {
      enabled: true,
      provider_type: "openai",
      display_name: "OpenAI",
      provider_plan: null,
      api_key: "***",
      base_url: "https://api.openai.com/v1",
      services: {
        chat: {
          enabled: true,
          api_key: "***",
          base_url: "https://api.openai.com/v1",
        },
        embedding: { enabled: false, api_key: "", base_url: "" },
        image_generation: {
          enabled: false,
          api_key: "",
          base_url: "",
          timeout: 180,
          native_protocol: null,
        },
        asr: { enabled: false, model: null, timeout: 90 },
        tts: {
          enabled: false,
          api_key: "",
          base_url: "",
          protocol: 'openai',
        },
      },
      api_format: "openai",
      custom_models: [],
      custom_default_model: "",
      model_metadata_overrides: {},
    };
    backendConfig.llm.selections.core.provider_id = "openai";
    backendConfig.llm.selections.core.model = "gpt-5.6";

    const legacyConfig = structuredClone(backendConfig);
    legacyConfig.llm.providers.openai.api_key = "sk-legacy-browser-secret";
    legacyConfig.llm.providers.openai.services.chat.api_key =
      "sk-legacy-browser-secret";
    const restored = restoreOnboardingProgress(
      JSON.stringify({
        version: 1,
        current: 2,
        values: legacyConfig,
        seedSlug: "ember",
      }),
      backendConfig,
      null,
    );

    expect(restored.values.llm.providers.openai.api_key).toBe("***");
    expect(restored.values.llm.providers.openai.services.chat.api_key).toBe(
      "***",
    );

    const serialized = serializeOnboardingProgress(restored);
    expect(serialized).not.toContain("sk-legacy-browser-secret");
    expect(serialized).not.toContain('"***"');
    expect(serialized).not.toContain("api_key");
    expect(JSON.parse(serialized).values).toEqual({
      preferences: { language: backendConfig.preferences.language, communication_language: "auto" },
    });
  });

  it("drops unknown legacy fields instead of copying possible credentials", () => {
    const sanitized = sanitizeStoredOnboardingProgress(JSON.stringify({
      version: 1,
      current: 1,
      values: {
        preferences: { language: "en" },
        llm: { providers: { openai: { api_key: "sk-values-secret" } } },
      },
      seedSlug: "ember",
      personaPreviewRoute: "chat",
      api_key: "sk-root-secret",
      unknownConfig: { token: "nested-secret" },
      customPersonas: [{
        slug: "ember",
        name: "Ember",
        apiKey: "sk-nested-allowed-secret",
        config: { authorization: "Bearer stale-token" },
      }],
    }));

    expect(sanitized).not.toBeNull();
    expect(sanitized).not.toContain("sk-values-secret");
    expect(sanitized).not.toContain("sk-root-secret");
    expect(sanitized).not.toContain("nested-secret");
    expect(sanitized).not.toContain("sk-nested-allowed-secret");
    expect(sanitized).not.toContain("stale-token");
    expect(JSON.parse(sanitized || "{}")).toEqual({
      version: 1,
      current: 1,
      values: { preferences: { language: "en" } },
      seedSlug: "ember",
      personaPreviewRoute: "chat",
      customPersonas: [{
        slug: "ember",
        name: "Ember",
        config: {},
      }],
    });
  });
});
