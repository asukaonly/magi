import { asEventHandler } from '@/utils/as-event-handler';
import { useAppNavigate as useNavigate } from '@/hooks/useAppNavigate';
import { getErrorMessage } from '@/utils/error-handler';
import React, {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import { toast } from "sonner";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";

import {
  CHAT_SESSION_KEY,
  DEFAULT_USER_ID,
  STORAGE_KEYS,
} from "@/constants/app";
import { useConversationStore } from "@/stores/conversation-store";
import {
  saveFirstChatSourceHandoff,
  type FirstChatHandoffSource,
} from "@/domain/chat/first-context";
import { syncOnboardingCompleted } from "@/runtime/desktop";
import { configApi } from "../../api/modules/config";
import type {
  LanguageCode,
  LLMConfig,
  SystemConfig,
} from "../../api/modules/config";
import { personasApi } from "../../api/modules/personas";
import type { SeedPreview } from "../../api/modules/personas";
import {
  listInstallable,
  type InstallableCatalogMode,
  type InstallableItem,
} from "../../api/modules/systemSuggestions";
import { OnboardingFrame } from "./OnboardingFrame";
import { ConnectionOnboarding } from "./ConnectionOnboarding";
import { getRuntimeConfig } from "@/runtime/config";
import CompletionScreen from "./CompletionScreen";
import FirstContextStep from "./FirstContextStep";
import LLMSetupStep from "./LLMSetupStep";
import { getMemoryModelStatus } from "./memoryModelStatus";
import { useLocalEmbeddingActivation } from "@/hooks/useLocalEmbeddingActivation";
import {
  PersonaPreviewChat,
  type CustomPersonaDraft,
  type PersonaCreationDraft,
} from "./PersonaPreviewChat";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { ArrowLeft, ArrowRight, Server } from "lucide-react";
import type { PluginInstallDoneInfo } from "../../stores/pluginInstallPanel";
import type { HistoryImportJob } from "@/api/modules/historyImports";
import { ImportPreviewExitDialog } from "@/components/history-imports/ImportPreviewExitDialog";
import type {
  HistoryImportFlowActionState,
  HistoryImportFlowHandle,
} from "@/components/history-imports/HistoryImportFlow";
import {
  ONBOARDING_TITLE_CLASS,
  ONBOARDING_PRIMARY_ACTION_CLASS,
  ONBOARDING_SECONDARY_ACTION_CLASS,
} from "./onboardingStyles";
import {
  useOnboardingProgress,
  type FirstContextProgress,
} from "./onboardingProgress";
import { useOnboardingLlmSetup } from "./useOnboardingLlmSetup";
import { usePersonaConfirmation } from "./usePersonaConfirmation";
import { useFirstContextSubmission } from "./useFirstContextSubmission";
import { waitForRuntimeReadyAfterOnboarding } from "./firstContextSubmissionFlow";
import type { PersonaPreviewRoute } from "./persona-preview/personaPreviewRoute";

const STORAGE_KEY = STORAGE_KEYS.ONBOARDING_STATE;
const ONBOARDING_SAVE_TIMEOUT_MS = 20_000;
const normalizeLanguageCode = (language?: string): LanguageCode =>
  language === "en" ? "en" : "zh";
const toI18nLanguage = (language?: string): "en" | "zh-CN" =>
  language === "en" ? "en" : "zh-CN";
const LLM_SETUP_STEP = 1;
const PERSONA_STEP = 2;
const FIRST_CONTEXT_STEP = 3;
const COMPLETE_STEP = 4;

interface FinishOnboardingOptions {
  destination?: "/" | "/chat";
  sessionId?: string | null;
  onError?: (message: string) => void;
}

class OnboardingTimeoutError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "OnboardingTimeoutError";
  }
}

function withTimeout<T>(
  promise: Promise<T>,
  timeoutMs: number,
  message: string,
): Promise<T> {
  let timeoutId: number | undefined;
  const timeoutPromise = new Promise<T>((_, reject) => {
    timeoutId = window.setTimeout(() => {
      reject(new OnboardingTimeoutError(message));
    }, timeoutMs);
  });

  return Promise.race([promise, timeoutPromise]).finally(() => {
    if (timeoutId !== undefined) {
      window.clearTimeout(timeoutId);
    }
  });
}

interface OnboardingFlowProps {
  initialConfig: SystemConfig;
}

export const OnboardingFlow: React.FC<OnboardingFlowProps> = ({
  initialConfig,
}) => {
  const { t, i18n } = useTranslation("onboarding");
  const storyNoticeId = useId();
  const runtimeConfig = getRuntimeConfig();
  const shouldReduceMotion = useReducedMotion();
  const navigate = useNavigate();
  const {
    state: onboardingProgress,
    stateRef: onboardingProgressRef,
    save: saveOnboardingProgress,
    clear: clearOnboardingProgress,
  } = useOnboardingProgress({ storageKey: STORAGE_KEY, initialConfig });
  const {
    current,
    seedSlug,
    customPersonas,
    personaCreationDraft,
    personaPreviewRoute,
    firstContextPluginIds,
    firstContextCountsByPluginId,
    firstContextSourceNamesByPluginId,
    firstContextProgress,
  } = onboardingProgress;
  const [saving, setSaving] = useState(false);
  const [choosingLocation, setChoosingLocation] = useState(false);
  const onboardingRevisionRef = useRef(initialConfig.revision);
  const draftWriteInFlightRef = useRef(false);
  const [writeIssue, setWriteIssue] = useState<'conflict' | 'unconfirmed' | null>(null);
  const recordWriteIssue = (error: unknown) => {
    if (typeof error === 'object' && error !== null && 'status' in error && (error.status === 409 || error.status === 428)) {
      setWriteIssue('conflict');
    } else if (error instanceof OnboardingTimeoutError) {
      setWriteIssue('unconfirmed');
    }
  };
  const [finishingRuntime, setFinishingRuntime] = useState(false);
  const [firstContextHistoryJob, setFirstContextHistoryJob] =
    useState<HistoryImportJob | null>(null);
  const [historyImportActionState, setHistoryImportActionState] =
    useState<HistoryImportFlowActionState>({
      canConfirm: false,
      busy: false,
      primaryAction: null,
    });
  const historyImportFlowRef = useRef<HistoryImportFlowHandle | null>(null);
  const [leavingPreview, setLeavingPreview] = useState(false);
  const finishInFlightRef = useRef(false);
  const [renderLanguage, setRenderLanguage] = useState(() =>
    toI18nLanguage(
      onboardingProgress.values.preferences?.language || "zh",
    ),
  );
  const llmSetup = useOnboardingLlmSetup(onboardingProgress.values.llm);
  const {
    value: llmValue,
    valid: llmValid,
    connectionTestState: llmConnectionTestState,
    connectionConfigPending: llmConnectionConfigPending,
    setValid: setLlmValid,
    setConnectionConfigPending: setLlmConnectionConfigPending,
    testConnection: testLlmConnection,
  } = llmSetup;
  const localEmbedding = useLocalEmbeddingActivation();
  const memoryModelStatus = getMemoryModelStatus(llmValue, initialConfig.memory);
  // True while a custom persona is being generated on the persona step.
  const [personaGenerating, setPersonaGenerating] = useState(false);
  const [installableItems, setInstallableItems] = useState<InstallableItem[]>(
    [],
  );
  const [installableCatalogMode, setInstallableCatalogMode] =
    useState<InstallableCatalogMode | null>(null);
  const [installableLoading, setInstallableLoading] = useState(true);
  const [installableError, setInstallableError] = useState<Error | null>(null);
  const installablePreloadStartedRef = useRef(false);
  const lastPersistedDraftFingerprintRef = useRef(
    JSON.stringify({
      language: initialConfig.preferences.language,
      llm: initialConfig.llm,
    }),
  );
  const initializedLanguageRef = useRef<LanguageCode | null>(null);
  const mountedRef = useRef(true);
  const loadInstallableSources = useCallback(async () => {
    setInstallableLoading(true);
    setInstallableError(null);
    try {
      const result = await listInstallable();
      if (mountedRef.current) {
        setInstallableItems(result.items);
        setInstallableCatalogMode(result.catalog_mode);
      }
    } catch (caught) {
      if (mountedRef.current) {
        setInstallableItems([]);
        setInstallableCatalogMode(null);
        setInstallableError(
          caught instanceof Error
            ? caught
            : new Error("Failed to load installable sources"),
        );
      }
    } finally {
      if (mountedRef.current) {
        setInstallableLoading(false);
      }
    }
  }, []);

  // Persona previews (loaded once on mount for the active locale).
  const [seedPreviews, setSeedPreviews] = useState<SeedPreview[]>([]);
  const [seedPreviewsLoading, setSeedPreviewsLoading] = useState(true);

  const debugI18n = localStorage.getItem("magi_i18n_debug") === "1";

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    const formLanguage = normalizeLanguageCode(
      onboardingProgress.values.preferences?.language,
    );
    if (initializedLanguageRef.current === formLanguage) {
      return;
    }
    initializedLanguageRef.current = formLanguage;
    const configuredLanguage = toI18nLanguage(formLanguage);

    localStorage.setItem("magi_language", formLanguage);
    document.documentElement.lang = configuredLanguage;
    setRenderLanguage(configuredLanguage);

    if ((i18n.resolvedLanguage || i18n.language) !== configuredLanguage) {
      void i18n.changeLanguage(configuredLanguage);
    }
  }, [
    i18n,
    onboardingProgress.values.preferences?.language,
  ]);

  // Runtime location is selected before the center-owned configuration steps.
  const steps = useMemo(
    () => [
      t("steps.location"),
      t("steps.llmSetup"),
      t("steps.personaPreview"),
      t("steps.firstContext"),
      t("steps.complete"),
    ],
    [t],
  );

  const isLastStep = current === steps.length - 1;
  const onboardingLanguage = renderLanguage.startsWith("zh") ? "zh" : "en";
  const readConfig = (): SystemConfig => ({
    ...onboardingProgressRef.current.values,
    preferences: {
      ...onboardingProgressRef.current.values.preferences,
      language: normalizeLanguageCode(onboardingProgressRef.current.values.preferences.language),
    },
  });

  // Seed locale folder ("zh" / "en"). Drives both which previews we load and
  // which preset folder the preview chat resolves a seed_slug against — they
  // must agree, or the backend can't find the seed.
  const seedLocale = onboardingLanguage;
  const selectedCustomPersona = useMemo(
    () => customPersonas.find((draft) => draft.slug === seedSlug) ?? null,
    [customPersonas, seedSlug],
  );
  const personaConfirmation = usePersonaConfirmation({
    seedSlug,
    seedLocale,
    selectedCustomPersona,
  });
  const personaConfirming = personaConfirmation.confirming;
  const personaConfirmationError = personaConfirmation.error;

  // Load persona seed previews for the current locale once on mount and when
  // language changes. This keeps the avatar rail in sync with i18n.
  useEffect(() => {
    let cancelled = false;
    const locale = seedLocale;
    setSeedPreviewsLoading(true);
    setSeedPreviews([]);
    void (async () => {
      try {
        const resp = await personasApi.seedPreviews(locale);
        if (cancelled) return;
        const data = resp.data ?? [];
        setSeedPreviews(Array.isArray(data) ? data : []);
      } catch {
        // Persona preview is best-effort; chat preview server may be offline.
      } finally {
        if (!cancelled) {
          setSeedPreviewsLoading(false);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [seedLocale]);

  useEffect(() => {
    if (current < 1 || installablePreloadStartedRef.current) {
      return;
    }

    installablePreloadStartedRef.current = true;
    void loadInstallableSources();
  }, [current, loadInstallableSources]);

  const saveProgress = (
    values: SystemConfig,
    nextSeedSlug?: string | null,
    nextCustomPersonas?: CustomPersonaDraft[],
    nextCurrent?: number,
    nextFirstContextPluginIds?: string[],
    nextFirstContextCountsByPluginId?: Record<string, number | null>,
    nextFirstContextProgress?: FirstContextProgress,
    nextPersonaCreationDraft?: PersonaCreationDraft | null,
    nextPersonaPreviewRoute?: PersonaPreviewRoute,
  ) => {
    const saved = onboardingProgressRef.current;
    saveOnboardingProgress({
      values,
      current: nextCurrent ?? saved.current,
      seedSlug:
        nextSeedSlug === undefined ? saved.seedSlug : nextSeedSlug,
      customPersonas: nextCustomPersonas ?? saved.customPersonas,
      personaCreationDraft:
        nextPersonaCreationDraft === undefined
          ? saved.personaCreationDraft
          : nextPersonaCreationDraft,
      personaPreviewRoute:
        nextPersonaPreviewRoute ?? saved.personaPreviewRoute,
      firstContextPluginIds:
        nextFirstContextPluginIds ?? saved.firstContextPluginIds,
      firstContextCountsByPluginId:
        nextFirstContextCountsByPluginId ??
        saved.firstContextCountsByPluginId,
      firstContextProgress:
        nextFirstContextProgress ?? saved.firstContextProgress,
    });
  };

  const updateFirstContextProgress = (
    update:
      | Partial<FirstContextProgress>
      | ((currentProgress: FirstContextProgress) => FirstContextProgress),
  ): FirstContextProgress => {
    const currentProgress =
      onboardingProgressRef.current.firstContextProgress;
    const nextProgress =
      typeof update === "function"
        ? update(currentProgress)
        : { ...currentProgress, ...update };
    saveProgress(
      readConfig(),
      onboardingProgressRef.current.seedSlug,
      onboardingProgressRef.current.customPersonas,
      onboardingProgressRef.current.current,
      onboardingProgressRef.current.firstContextPluginIds,
      onboardingProgressRef.current.firstContextCountsByPluginId,
      nextProgress,
    );
    return nextProgress;
  };


  useEffect(() => {
    if (!debugI18n) return;
    const handleLanguageChanged = (lng: string) => {
      console.info("[onboarding:i18n] languageChanged", { lng });
    };
    i18n.on("languageChanged", handleLanguageChanged);
    return () => {
      i18n.off("languageChanged", handleLanguageChanged);
    };
  }, [debugI18n, i18n]);

  useEffect(() => {
    const handleLanguageChanged = (lng: string) => {
      setRenderLanguage(toI18nLanguage(lng));
    };
    i18n.on("languageChanged", handleLanguageChanged);
    return () => {
      i18n.off("languageChanged", handleLanguageChanged);
    };
  }, [i18n]);

  const handleLlmChange = (next: LLMConfig) => {
    llmSetup.change(next);
    saveProgress({ ...readConfig(), llm: next });
  };

  const invalidatePersonaConfirmation = personaConfirmation.invalidate;
  const confirmPersonaSelection = (): Promise<boolean> =>
    personaConfirmation.confirm(() => {
      saveProgress(
        readConfig(),
        seedSlug,
        onboardingProgressRef.current.customPersonas,
      );
    });

  const markFirstContextHandled = () => {
    const values = readConfig();
    if (!values.preferences) {
      values.preferences = { ...initialConfig.preferences };
    }
    saveProgress(
      values,
      seedSlug,
      customPersonas,
      COMPLETE_STEP,
      firstContextPluginIds,
      firstContextCountsByPluginId,
    );
  };

  const finishFirstContextStep = () => {
    markFirstContextHandled();
  };

  const handleHistoryImportActionStateChange = useCallback(
    (state: HistoryImportFlowActionState) => {
      setHistoryImportActionState((currentState) =>
        currentState.canConfirm === state.canConfirm &&
        currentState.primaryAction === state.primaryAction &&
        currentState.busy === state.busy
          ? currentState
          : state,
      );
    },
    [],
  );

  const abandonHistoryImport = async (): Promise<void> => {
    if (historyImportActionState.busy) {
      return;
    }
    const discarded = await historyImportFlowRef.current?.discard();
    if (discarded) {
      finishFirstContextStep();
    }
  };

  const handleFirstContextConnectDone = (
    pluginId: string,
    info?: PluginInstallDoneInfo,
  ) => {
    const values = readConfig();
    const count =
      typeof info?.firstContextCount === "number" &&
      Number.isFinite(info.firstContextCount)
        ? info.firstContextCount
        : null;

    const saved = onboardingProgressRef.current;
    const nextPluginIds = saved.firstContextPluginIds.includes(pluginId)
      ? saved.firstContextPluginIds
      : [...saved.firstContextPluginIds, pluginId];
    const nextCounts = {
      ...saved.firstContextCountsByPluginId,
      [pluginId]: count,
    };
    const names = { ...saved.firstContextSourceNamesByPluginId };
    const connections = { ...saved.firstContextConnectionIdsByPluginId };
    if (info?.sourceName?.trim()) names[pluginId] = info.sourceName.trim();
    else delete names[pluginId];
    if (info?.connectionId?.trim()) connections[pluginId] = info.connectionId.trim();
    else delete connections[pluginId];
    saveOnboardingProgress({
      values,
      current: FIRST_CONTEXT_STEP,
      firstContextPluginIds: nextPluginIds,
      firstContextCountsByPluginId: nextCounts,
      firstContextSourceNamesByPluginId: names,
      firstContextConnectionIdsByPluginId: connections,
    });
  };

  const persistOnboardingDraft = async (): Promise<boolean> => {
    if (writeIssue || draftWriteInFlightRef.current) return false;
    const values = readConfig();
    if (!values.preferences) {
      values.preferences = { ...initialConfig.preferences };
    }
    values.llm = llmValue;
    const payload = {
      language: normalizeLanguageCode(values.preferences.language),
      llm: values.llm,
    };
    const fingerprint = JSON.stringify(payload);
    if (lastPersistedDraftFingerprintRef.current === fingerprint) {
      return true;
    }

    setSaving(true);
    draftWriteInFlightRef.current = true;
    try {
      const response = await withTimeout(
        configApi.updateOnboardingDraft({ ...payload, revision: onboardingRevisionRef.current ?? '' }),
        ONBOARDING_SAVE_TIMEOUT_MS,
        t("messages.saveTimedOut"),
      );
      const revision = response.data?.revision;
      if (typeof revision !== 'string' || !/^[a-f0-9]{64}$/.test(revision)) throw new Error('Onboarding save response is missing its revision');
      if (!mountedRef.current) return false;
      onboardingRevisionRef.current = revision;
      values.revision = revision;
      lastPersistedDraftFingerprintRef.current = fingerprint;
      saveProgress(values);
      return true;
    } catch (error) {
      if (!mountedRef.current) return false;
      recordWriteIssue(error);
      toast.error(getErrorMessage(error) || t("messages.saveFailed"));
      return false;
    } finally {
      draftWriteInFlightRef.current = false;
      if (mountedRef.current) setSaving(false);
    }
  };

  const testAndPersistLlmConnection = async (
    force = false,
  ): Promise<boolean> => {
    if (!(await testLlmConnection(force)) || !mountedRef.current) {
      return false;
    }
    return persistOnboardingDraft();
  };

  const enterAppAfterCompletion = (
    language: string | undefined,
    destination: "/" | "/chat" = "/",
    sessionId?: string | null,
  ) => {
    // From now on, closing the window hides to the tray instead of quitting.
    // Best-effort: a full reload below re-syncs from backend config anyway.
    void syncOnboardingCompleted(true);
    const normalizedSessionId = String(sessionId || "").trim();
    if (normalizedSessionId) {
      localStorage.setItem(
        CHAT_SESSION_KEY(DEFAULT_USER_ID),
        normalizedSessionId,
      );
      useConversationStore.getState().setCurrentSessionId(normalizedSessionId);
    }
    const savedProgress = onboardingProgressRef.current;
    const handoffSources: FirstChatHandoffSource[] = savedProgress.firstContextPluginIds.map(
      (pluginId) => ({
        pluginId,
        connectionId: savedProgress.firstContextConnectionIdsByPluginId[pluginId],
        sourceName: savedProgress.firstContextSourceNamesByPluginId[pluginId] ?? null,
        syncedCount: savedProgress.firstContextCountsByPluginId[pluginId] ?? null,
      }),
    );
    const historyPreparedCount = savedProgress.firstContextProgress.historyPreparedCount;
    if (handoffSources.length > 0 || historyPreparedCount > 0) {
      saveFirstChatSourceHandoff({
        kind:
          handoffSources.length > 0 && historyPreparedCount > 0
            ? "mixed"
            : handoffSources.length > 0
              ? "sources"
              : "history",
        sessionId: normalizedSessionId || undefined,
        sources: handoffSources,
        historyPreparedCount,
        historyJobId: historyPreparedCount > 0 ? savedProgress.firstContextProgress.historyImportJobId ?? undefined : undefined,
        createdAt: Date.now(),
      });
    }
    clearOnboardingProgress();
    if (language) {
      localStorage.setItem("magi_language", language);
    }
    if (language !== initialConfig.preferences.language) {
      window.location.href = destination;
      return;
    }
    navigate(destination);
  };

  const recoverCompletedOnboarding = async (
    options: FinishOnboardingOptions = {},
  ): Promise<boolean> => {
    try {
      const response = await configApi.getOnboardingStatus();
      if (response.data?.completed !== true) {
        return false;
      }
      const values = readConfig();
      enterAppAfterCompletion(
        values.preferences?.language,
        options.destination,
        options.sessionId,
      );
      return true;
    } catch {
      return false;
    }
  };

  const handleFinish = async (
    options: FinishOnboardingOptions = {},
  ): Promise<boolean> => {
    if (finishInFlightRef.current || draftWriteInFlightRef.current || writeIssue) {
      return false;
    }
    finishInFlightRef.current = true;
    setSaving(true);

    try {
      const values = readConfig();
      values.preferences.onboarding_completed = true;
      // Ensure the latest LLM state and selected persona slug land in the payload.
      values.llm = llmValue;
      await withTimeout(
        configApi.completeOnboarding({
          revision: onboardingRevisionRef.current ?? '',
          language: values.preferences.language,
          llm: values.llm,
        }),
        ONBOARDING_SAVE_TIMEOUT_MS,
        t("messages.saveTimedOut"),
      );

      setFinishingRuntime(true);
      const runtimeSnapshot = await waitForRuntimeReadyAfterOnboarding();
      setFinishingRuntime(false);

      if (!runtimeSnapshot?.runtime_ready) {
        toast.warning(t("messages.runtimeStartingSlow"));
      }

      enterAppAfterCompletion(
        values.preferences.language,
        options.destination,
        options.sessionId,
      );
      return true;
    } catch (error) {
      if (await recoverCompletedOnboarding(options)) {
        return true;
      }
      recordWriteIssue(error);
      const message = options.onError
        ? t("firstContext.story.errors.finishFailed")
        : error instanceof OnboardingTimeoutError
          ? error.message
          : t("messages.saveFailed");
      if (options.onError) {
        options.onError(message);
      } else {
        toast.error(message);
      }
      return false;
    } finally {
      finishInFlightRef.current = false;
      setSaving(false);
      setFinishingRuntime(false);
    }
  };

  const firstContextSubmission = useFirstContextSubmission({
    progress: firstContextProgress,
    readProgress: () =>
      onboardingProgressRef.current.firstContextProgress,
    updateProgress: updateFirstContextProgress,
    finishOnboarding: handleFinish,
  });
  const firstContextStorySubmitting = firstContextSubmission.submitting;
  const firstContextStoryError = firstContextSubmission.error;

  /** Keep device language available throughout setup. */
  const handleLanguageChange = (lang: "zh" | "en") => {
    const values = readConfig();
    saveProgress({ ...values, preferences: { ...values.preferences, language: lang } });
    localStorage.setItem("magi_language", lang);
    const mapped = toI18nLanguage(lang);
    document.documentElement.lang = mapped;
    setRenderLanguage(mapped);
    void i18n.changeLanguage(mapped);
  };

  const handleNext = async () => {
    if (writeIssue || nextDisabled) return;
    if (current === LLM_SETUP_STEP) {
      if (!llmValid) {
        toast.warning(t("llm.completeSelections"));
        return;
      }
      if (!(await testAndPersistLlmConnection())) {
        return;
      }
    }

    if (current === PERSONA_STEP) {
      if (!(await confirmPersonaSelection())) {
        return;
      }
      const persisted = await persistOnboardingDraft();
      if (!persisted) {
        return;
      }
    }

    if (current === FIRST_CONTEXT_STEP) {
      if (firstContextProgress.route === "question") {
        await firstContextSubmission.submit();
        return;
      }
      if (firstContextProgress.route === "history") {
        if (historyImportRestoring || historyImportActionState.busy) {
          return;
        }
        if (historyImportAwaitingConfirmation) {
          await historyImportFlowRef.current?.confirm();
          return;
        }
      }
      finishFirstContextStep();
      return;
    }

    if (isLastStep) {
      await handleFinish();
      return;
    }

    const next = Math.min(steps.length - 1, current + 1);
    saveProgress(readConfig(), seedSlug, customPersonas, next);
  };

  const handlePrev = () => {
    if (previousDisabled) return;
    if (isFirstContextHistoryRoute && firstContextHistoryJob?.status === "preview_ready") {
      setLeavingPreview(true);
      return;
    }
    if (current === LLM_SETUP_STEP) {
      setChoosingLocation(true);
      return;
    }
    if (
      current === FIRST_CONTEXT_STEP &&
      firstContextProgress.route !== "choose"
    ) {
      firstContextSubmission.changeRoute("choose");
      return;
    }
    const prev = Math.max(LLM_SETUP_STEP, current - 1);
    saveProgress(readConfig(), seedSlug, customPersonas, prev);
  };

  const returnFromPreview = async (discard: boolean) => {
    if (historyImportActionState.busy) return;
    const canLeave = !discard || await historyImportFlowRef.current?.discard();
    if (!mountedRef.current) return;
    setLeavingPreview(false);
    // The import editor owns the failure message and the retryable selection.
    if (canLeave) firstContextSubmission.changeRoute("choose");
  };

  const isFirstContextQuestionRoute =
    current === FIRST_CONTEXT_STEP &&
    firstContextProgress.route === "question";
  const isFirstContextHistoryRoute =
    current === FIRST_CONTEXT_STEP &&
    firstContextProgress.route === "history";
  const historyImportRestoring = Boolean(
    isFirstContextHistoryRoute &&
      firstContextProgress.historyImportJobId &&
      firstContextHistoryJob?.job_id !==
        firstContextProgress.historyImportJobId,
  );
  const historyImportAwaitingConfirmation = Boolean(
    isFirstContextHistoryRoute &&
      firstContextHistoryJob &&
      !firstContextHistoryJob.quick_ready &&
      ["preview_ready", "failed"].includes(firstContextHistoryJob.status),
  );
  const historyImportPreparingSelection = Boolean(
    isFirstContextHistoryRoute &&
      ((!firstContextHistoryJob && historyImportActionState.busy) ||
        (firstContextHistoryJob &&
          !firstContextHistoryJob.quick_ready &&
          ["ready", "running"].includes(firstContextHistoryJob.status))),
  );
  const previousLabel =
    current === FIRST_CONTEXT_STEP && firstContextProgress.route !== "choose"
      ? t("firstContext.routes.back")
      : t("actions.previous");
  const nextLabel =
    isLastStep
      ? t("actions.enterApp")
      : isFirstContextQuestionRoute
      ? firstContextStorySubmitting
        ? t("firstContext.story.submitting")
        : firstContextProgress.submitted ||
            firstContextProgress.sendUncertain
          ? t("firstContext.story.retryEntering")
          : t("firstContext.story.submit")
      : current === FIRST_CONTEXT_STEP
      ? historyImportRestoring || historyImportPreparingSelection
        ? t("firstContext.history.loading")
        : historyImportAwaitingConfirmation
          ? historyImportActionState.busy
            ? historyImportActionState.primaryAction === "resume"
              ? t("firstContext.history.failed.retrying")
              : t("firstContext.history.preview.importing")
            : historyImportActionState.primaryAction === "resume"
              ? t("firstContext.history.failed.retry")
              : t("firstContext.history.preview.confirm")
          : firstContextPluginIds.length > 0 ||
              firstContextProgress.historyPreparedCount > 0
            ? t("actions.finishContext")
            : t("actions.skipContext")
      : t("actions.next");
  const navigationPending =
    saving ||
    finishingRuntime ||
    llmConnectionTestState.loading ||
    llmConnectionConfigPending ||
    firstContextStorySubmitting ||
    (current === PERSONA_STEP && (personaGenerating || personaConfirming)) ||
    (isFirstContextHistoryRoute && historyImportActionState.busy);
  const previousDisabled =
    navigationPending ||
    (current === FIRST_CONTEXT_STEP &&
      (firstContextProgress.submitted ||
        firstContextProgress.sendUncertain));
  const nextDisabled =
    navigationPending ||
    (current === LLM_SETUP_STEP && !llmValid) ||
    historyImportRestoring ||
    historyImportPreparingSelection ||
    (historyImportAwaitingConfirmation && !historyImportActionState.canConfirm);

  const renderStepContent = () => {
    if (current === LLM_SETUP_STEP) {
      return (
        <LLMSetupStep
          disabled={saving || llmConnectionTestState.loading}
          value={llmValue}
          hasProviderDraft={llmSetup.hasProviderDraft}
          memoryModelStatus={memoryModelStatus}
          localEmbedding={localEmbedding}
          onChange={handleLlmChange}
          onValid={setLlmValid}
          connectionTestState={llmConnectionTestState}
          onTestConnection={testAndPersistLlmConnection}
          onConnectionConfigPendingChange={setLlmConnectionConfigPending}
        />
      );
    }

    if (current === PERSONA_STEP) {
      return (
        <PersonaPreviewChat
          previews={seedPreviews}
          previewsLoading={seedPreviewsLoading}
          activeSeed={seedSlug}
          disabled={personaConfirming || saving}
          confirmationError={personaConfirmationError}
          locale={seedLocale}
          llmConfig={llmValue}
          initialCustomPersonas={customPersonas}
          initialCreationDraft={personaCreationDraft}
          initialRoute={personaPreviewRoute}
          onActiveSeedChange={(slug) => {
            const saved = onboardingProgressRef.current;
            if (slug === saved.seedSlug) {
              return;
            }
            invalidatePersonaConfirmation();
            saveProgress(
              readConfig(),
              slug,
              saved.customPersonas,
            );
          }}
          onCustomPersonasChange={(drafts) => {
            invalidatePersonaConfirmation();
            const saved = onboardingProgressRef.current;
            saveProgress(
              readConfig(),
              saved.seedSlug,
              drafts,
            );
          }}
          onCreationDraftChange={(draft) => {
            const saved = onboardingProgressRef.current;
            saveProgress(
              readConfig(),
              saved.seedSlug,
              saved.customPersonas,
              saved.current,
              saved.firstContextPluginIds,
              saved.firstContextCountsByPluginId,
              saved.firstContextProgress,
              draft,
            );
          }}
          onRouteChange={(route) => {
            const saved = onboardingProgressRef.current;
            saveProgress(
              readConfig(),
              saved.seedSlug,
              saved.customPersonas,
              saved.current,
              saved.firstContextPluginIds,
              saved.firstContextCountsByPluginId,
              saved.firstContextProgress,
              saved.personaCreationDraft,
              route,
            );
          }}
          onGeneratingChange={setPersonaGenerating}
        />
      );
    }

    if (current === FIRST_CONTEXT_STEP) {
      return (
        <FirstContextStep
          memoryModelStatus={localEmbedding.state === 'ready' || localEmbedding.state === 'downloading' ? null : memoryModelStatus}
          embeddingModel={llmValue.selections.embedding.model}
          route={firstContextProgress.route}
          questionId={firstContextProgress.questionId}
          storyDraft={firstContextProgress.draft}
          storySubmitting={firstContextStorySubmitting}
          storyLocked={
            firstContextSubmission.locked
          }
          storySubmitted={firstContextSubmission.submitted}
          storyError={firstContextStoryError}
          historyImportJobId={firstContextProgress.historyImportJobId}
          historyImportFlowRef={historyImportFlowRef}
          onHistoryImportUpdate={(job: HistoryImportJob | null) => {
            setFirstContextHistoryJob(job);
            updateFirstContextProgress({
              historyImportJobId: job?.job_id ?? null,
              historyPreparedCount: job?.quick_ready
                ? job.quick_imported_count
                : 0,
            });
          }}
          onHistoryImportActionStateChange={
            handleHistoryImportActionStateChange
          }
          onRouteChange={firstContextSubmission.changeRoute}
          onQuestionChange={firstContextSubmission.changeQuestion}
          onStoryDraftChange={firstContextSubmission.changeDraft}
          onStoryContinueWithoutConfirmation={() =>
            void firstContextSubmission.continueWithoutConfirmation()
          }
          installableItems={installableItems}
          installableCatalogMode={installableCatalogMode}
          installableLoading={installableLoading}
          installableError={installableError}
          onRetryInstallable={asEventHandler(loadInstallableSources)}
          connectedPluginIds={firstContextPluginIds}
          onConnectDone={handleFirstContextConnectDone}
        />
      );
    }

    if (current === COMPLETE_STEP) {
      const connectedSources = firstContextPluginIds.map(
        (pluginId) => ({
          pluginId,
          sourceName: firstContextSourceNamesByPluginId[pluginId] ?? null,
          connectionId: onboardingProgress.firstContextConnectionIdsByPluginId[pluginId],
          syncedCount: firstContextCountsByPluginId[pluginId] ?? null,
        }),
      );
      return (
        <CompletionScreen
          connectedSourceCount={firstContextPluginIds.length}
          connectedSources={connectedSources}
          historyPreparedCount={firstContextProgress.historyPreparedCount}
          historyJobId={firstContextProgress.historyImportJobId ?? undefined}
        />
      );
    }

    return null;
  };

  if (choosingLocation) {
    return <ConnectionOnboarding
      initialStep="location"
      offerDemo
      initialLocation={runtimeConfig.mode ?? 'local'}
      onUseActive={() => setChoosingLocation(false)}
      onLanguageChange={handleLanguageChange}
    />;
  }

  // Guided phase: step-by-step config
  return (
    <OnboardingFrame
      steps={steps}
      sampleAccess={previousDisabled || historyImportRestoring ? 'disabled' : 'enabled'}
      current={current}
      language={onboardingLanguage}
      onLanguageChange={handleLanguageChange}
      languageDisabled={navigationPending}
      column={current === LLM_SETUP_STEP ? "models" :
        current === FIRST_CONTEXT_STEP && firstContextProgress.route === "activity" ? "sources" : "workspace"}
      scrollable={current === LLM_SETUP_STEP}
      footer={
        <div className={`flex items-center gap-3 ${isLastStep ? "justify-end" : "justify-between"}`}>
          {!isLastStep ? <Button
            variant="ghost"
            size="lg"
            className={ONBOARDING_SECONDARY_ACTION_CLASS}
            onClick={handlePrev}
            disabled={previousDisabled}
          >
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            {previousLabel}
          </Button> : null}
          {isFirstContextQuestionRoute && (
            <p id={storyNoticeId} className="min-w-0 max-w-2xl text-xs leading-5 text-muted-foreground">
              {t("firstContext.story.privacyNote")}
            </p>
          )}
          <div className="flex items-center gap-2">
            {historyImportAwaitingConfirmation ? (
              <Button
                type="button"
                variant="ghost"
                size="lg"
                className={ONBOARDING_SECONDARY_ACTION_CLASS}
                onClick={() => void abandonHistoryImport()}
                disabled={historyImportActionState.busy}
              >
                {t("actions.abandonImport")}
              </Button>
            ) : null}
            <Button
              size="lg"
              data-testid={
                isFirstContextQuestionRoute
                  ? "first-context-story-submit"
                  : undefined
              }
              aria-describedby={isFirstContextQuestionRoute ? storyNoticeId : undefined}
              className={ONBOARDING_PRIMARY_ACTION_CLASS}
              onClick={asEventHandler(handleNext)}
              disabled={nextDisabled || writeIssue !== null}
            >
              {current === LLM_SETUP_STEP && llmConnectionTestState.loading
                ? t("llm.actions.testingConnection")
                : current === PERSONA_STEP && personaConfirming
                  ? t("actions.activatingPersona")
                  : finishingRuntime
                    ? t("actions.startingRuntime")
                    : saving ? t("actions.saving") : nextLabel}
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
            </Button>
          </div>
        </div>
      }
    >
      <>
        <ImportPreviewExitDialog
          open={leavingPreview}
          busy={historyImportActionState.busy}
          onCancel={() => setLeavingPreview(false)}
          onKeep={asEventHandler(() => returnFromPreview(false))}
          onDiscard={asEventHandler(() => returnFromPreview(true))}
        />
        {runtimeConfig.mode === 'remote' ? (
          <aside aria-label={t('remoteSetup.title')} className="mb-5 flex shrink-0 items-start gap-3 border-b border-border/60 pb-4">
            <Server className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <p className="text-sm font-medium">{t('remoteSetup.title')}</p>
                <p className="break-all text-xs text-muted-foreground">{new URL(runtimeConfig.apiBaseUrl).origin}</p>
              </div>
              <p className="mt-1 text-xs leading-5 text-muted-foreground">{t('remoteSetup.description')}</p>
            </div>
          </aside>
        ) : null}
        {writeIssue ? <div role="alert" className="m-4 rounded-md border border-amber-500/40 p-3 text-sm">
          <p>{t(`messages.${writeIssue === 'conflict' ? 'centerConflict' : 'saveUnconfirmed'}`)}</p>
          <Button className="mt-2" variant="outline" disabled={saving} onClick={() => window.location.reload()}>{t('messages.reloadCenter')}</Button>
        </div> : null}
        <AnimatePresence mode="wait">
          <motion.div
            className="flex h-full min-h-0 flex-1 flex-col"
            key={current}
            initial={shouldReduceMotion ? false : { opacity: 0, x: 16 }}
            animate={{ opacity: 1, x: 0 }}
            exit={shouldReduceMotion ? undefined : { opacity: 0, x: -12 }}
            transition={{
              duration: shouldReduceMotion ? 0 : 0.26,
              ease: [0.22, 1, 0.36, 1],
            }}
          >
            {current === LLM_SETUP_STEP ? (
              <header className="mb-6 shrink-0">
                <h1 className={ONBOARDING_TITLE_CLASS}>
                  {steps[current]}
                </h1>
              </header>
            ) : null}
            {renderStepContent()}
          </motion.div>
        </AnimatePresence>
      </>
    </OnboardingFrame>
  );
};

export default OnboardingFlow;
