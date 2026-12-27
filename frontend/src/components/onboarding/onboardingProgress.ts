import { centerLocalStorage } from '@/runtime/center-storage';
import { useCallback, useReducer, useRef } from "react";
import type { OnboardingPrecondition } from "@/api/modules/messages";
import type { SystemConfig } from "../../api/modules/config";
import {
  FIRST_CONTEXT_QUESTION_IDS,
  isFirstContextQuestionId,
  isFirstContextRoute,
  type FirstContextQuestionId,
  type FirstContextRoute,
} from "./FirstContextStep";
import {
  creationDraftSchema,
  customPersonaDraftSchema,
  type CustomPersonaDraft,
  type PersonaCreationDraft,
} from "@/components/personality/authoring/personaCreationModel";
import {
  isPersonaPreviewRoute,
  type PersonaPreviewRoute,
} from "./persona-preview/personaPreviewRoute";
import {
  ONBOARDING_PROGRESS_VERSION,
  isCommunicationLanguage,
  sanitizeOnboardingProgressStorage,
  stripOnboardingCredentialFields,
} from "./onboardingStorage";

export { ONBOARDING_PROGRESS_VERSION } from "./onboardingStorage";
const LLM_SETUP_STEP = 1;
const COMPLETE_STEP = 4;

export interface FirstContextProgress {
  route: FirstContextRoute;
  questionId: FirstContextQuestionId;
  seenQuestionIds: FirstContextQuestionId[];
  draft: string;
  sessionCreationKey: string | null;
  sessionId: string | null;
  turnId: string | null;
  messageId: string | null;
  historyImportJobId: string | null;
  historyPreparedCount: number;
  submitted: boolean;
  sendUncertain: boolean;
  admission?: OnboardingPrecondition;
}

export const DEFAULT_FIRST_CONTEXT_PROGRESS: FirstContextProgress = {
  route: "choose",
  questionId: FIRST_CONTEXT_QUESTION_IDS[0],
  seenQuestionIds: [FIRST_CONTEXT_QUESTION_IDS[0]],
  draft: "",
  sessionCreationKey: null,
  sessionId: null,
  turnId: null,
  messageId: null,
  historyImportJobId: null,
  historyPreparedCount: 0,
  submitted: false,
  sendUncertain: false,
};

export interface OnboardingProgressState {
  version: typeof ONBOARDING_PROGRESS_VERSION;
  current: number;
  values: SystemConfig;
  seedSlug: string | null;
  customPersonas: CustomPersonaDraft[];
  personaCreationDraft: PersonaCreationDraft | null;
  personaPreviewRoute: PersonaPreviewRoute;
  firstContextPluginIds: string[];
  firstContextCountsByPluginId: Record<string, number | null>;
  firstContextSourceNamesByPluginId: Record<string, string>;
  firstContextConnectionIdsByPluginId: Record<string, string>;
  firstContextProgress: FirstContextProgress;
}

export interface SaveOnboardingProgress {
  values: SystemConfig;
  current?: number;
  seedSlug?: string | null;
  customPersonas?: CustomPersonaDraft[];
  personaCreationDraft?: PersonaCreationDraft | null;
  personaPreviewRoute?: PersonaPreviewRoute;
  firstContextPluginIds?: string[];
  firstContextCountsByPluginId?: Record<string, number | null>;
  firstContextSourceNamesByPluginId?: Record<string, string>;
  firstContextConnectionIdsByPluginId?: Record<string, string>;
  firstContextProgress?: FirstContextProgress;
}

type OnboardingProgressAction = {
  type: "save";
  progress: SaveOnboardingProgress;
};

interface PersistedOnboardingValues {
  revision?: string;
  preferences: Pick<SystemConfig["preferences"], "language" | "communication_language">;
}

interface PersistedOnboardingProgressState
  extends Omit<OnboardingProgressState, "values"> {
  values: PersistedOnboardingValues;
}

/**
 * Keep browser-owned onboarding state limited to non-sensitive UI progress.
 * The backend owns the complete LLM draft, including every credential.
 */
export function serializeOnboardingProgress(
  state: OnboardingProgressState,
): string {
  const snapshot: PersistedOnboardingProgressState = {
    version: state.version,
    current: state.current,
    values: {
      revision: state.values.revision ?? undefined,
      preferences: {
        language: state.values.preferences.language,
        communication_language: state.values.preferences.communication_language,
      },
    },
    seedSlug: state.seedSlug,
    customPersonas: stripOnboardingCredentialFields(
      state.customPersonas,
    ) as CustomPersonaDraft[],
    personaCreationDraft: stripOnboardingCredentialFields(
      state.personaCreationDraft,
    ) as PersonaCreationDraft | null,
    personaPreviewRoute: state.personaPreviewRoute,
    firstContextPluginIds: state.firstContextPluginIds,
    firstContextCountsByPluginId: stripOnboardingCredentialFields(
      state.firstContextCountsByPluginId,
    ) as Record<string, number | null>,
    firstContextSourceNamesByPluginId: stripOnboardingCredentialFields(
      state.firstContextSourceNamesByPluginId,
    ) as Record<string, string>,
    firstContextConnectionIdsByPluginId: stripOnboardingCredentialFields(
      state.firstContextConnectionIdsByPluginId,
    ) as Record<string, string>,
    firstContextProgress: stripOnboardingCredentialFields(
      state.firstContextProgress,
    ) as FirstContextProgress,
  };
  return JSON.stringify(snapshot);
}

function normalizeFirstContextProgress(
  raw: unknown,
): FirstContextProgress {
  if (!raw || typeof raw !== "object") {
    return DEFAULT_FIRST_CONTEXT_PROGRESS;
  }
  const candidate = raw as Partial<FirstContextProgress>;
  const sessionCreationKey =
    typeof candidate.sessionCreationKey === "string" &&
    candidate.sessionCreationKey.trim()
      ? candidate.sessionCreationKey.trim()
      : null;
  const sessionId =
    sessionCreationKey &&
    typeof candidate.sessionId === "string" &&
    candidate.sessionId.trim()
      ? candidate.sessionId.trim()
      : null;
  const turnId =
    typeof candidate.turnId === "string" && candidate.turnId.trim()
      ? candidate.turnId.trim()
      : null;
  const messageId =
    typeof candidate.messageId === "string" && candidate.messageId.trim()
      ? candidate.messageId.trim()
      : null;
  const submitted = Boolean(candidate.submitted && sessionId && turnId);
  const sendUncertain = Boolean(candidate.sendUncertain && sessionId && turnId && !submitted);
  const pending = candidate.admission;
  const admission = sendUncertain && pending &&
    typeof pending.revision === "string" && /^[a-f0-9]{64}$/.test(pending.revision) &&
    typeof pending.persona_id === "string" && pending.persona_id.trim() && pending.persona_id.length <= 256
    ? { revision: pending.revision, persona_id: pending.persona_id.trim() }
    : undefined;
  const historyImportJobId =
    typeof candidate.historyImportJobId === "string" &&
    candidate.historyImportJobId.trim()
      ? candidate.historyImportJobId.trim()
      : null;
  const questionId = isFirstContextQuestionId(candidate.questionId)
    ? candidate.questionId
    : DEFAULT_FIRST_CONTEXT_PROGRESS.questionId;
  const seenQuestionIds = Array.isArray(candidate.seenQuestionIds)
    ? candidate.seenQuestionIds.filter(isFirstContextQuestionId)
    : [];

  return {
    route: isFirstContextRoute(candidate.route)
      ? candidate.route
      : DEFAULT_FIRST_CONTEXT_PROGRESS.route,
    questionId,
    seenQuestionIds: seenQuestionIds.includes(questionId)
      ? seenQuestionIds
      : [...seenQuestionIds, questionId],
    draft: typeof candidate.draft === "string" ? candidate.draft : "",
    sessionCreationKey,
    sessionId,
    turnId,
    messageId,
    historyImportJobId,
    historyPreparedCount:
      historyImportJobId &&
      typeof candidate.historyPreparedCount === "number" &&
      Number.isFinite(candidate.historyPreparedCount)
        ? Math.max(0, Math.floor(candidate.historyPreparedCount))
        : 0,
    submitted,
    sendUncertain,
    ...(admission ? { admission } : {}),
  };
}

function normalizeCounts(
  raw: unknown,
): Record<string, number | null> {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return {};
  }
  const counts: Record<string, number | null> = {};
  for (const [pluginId, count] of Object.entries(raw as Record<string, unknown>)) {
    if (typeof count === "number" || count === null) {
      counts[pluginId] = count;
    }
  }
  return counts;
}

function normalizePluginStrings(
  raw: unknown,
): Record<string, string> {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return {};
  }
  const names: Record<string, string> = {};
  for (const [pluginId, sourceName] of Object.entries(raw as Record<string, unknown>)) {
    if (typeof sourceName === "string" && sourceName.trim()) {
      names[pluginId] = sourceName.trim();
    }
  }
  return names;
}

function createInitialProgress(
  initialConfig: SystemConfig,
): OnboardingProgressState {
  return {
    version: ONBOARDING_PROGRESS_VERSION,
    current: LLM_SETUP_STEP,
    values: initialConfig,
    seedSlug: null,
    customPersonas: [],
    personaCreationDraft: null,
    personaPreviewRoute: "picker",
    firstContextPluginIds: [],
    firstContextCountsByPluginId: {},
    firstContextSourceNamesByPluginId: {},
    firstContextConnectionIdsByPluginId: {},
    firstContextProgress: DEFAULT_FIRST_CONTEXT_PROGRESS,
  };
}

export function restoreOnboardingProgress(
  serialized: string | null,
  initialConfig: SystemConfig,
  savedLanguage: string | null,
): OnboardingProgressState {
  const fallback = createInitialProgress(initialConfig);
  if (!serialized) return fallback;

  try {
    const parsed = JSON.parse(serialized) as Partial<OnboardingProgressState>;
    if (
      parsed.version !== ONBOARDING_PROGRESS_VERSION ||
      !parsed.values ||
      typeof parsed.values !== "object"
    ) {
      return fallback;
    }
    const recoveredStep =
      typeof parsed.current === "number"
        ? Math.max(LLM_SETUP_STEP, Math.min(COMPLETE_STEP, parsed.current))
        : LLM_SETUP_STEP;
    const persistedPreferences = (
      parsed.values as Partial<SystemConfig>
    ).preferences;
    const values: SystemConfig = {
      ...initialConfig,
      preferences: {
        ...initialConfig.preferences,
        language: savedLanguage === "en" || savedLanguage === "zh"
          ? savedLanguage
          : persistedPreferences?.language === "en" || persistedPreferences?.language === "zh"
            ? persistedPreferences.language : initialConfig.preferences.language,
        communication_language:
          initialConfig.revision && parsed.values.revision === initialConfig.revision &&
          isCommunicationLanguage(persistedPreferences?.communication_language)
            ? persistedPreferences.communication_language
            : initialConfig.preferences.communication_language,
      },
    };
    return {
      version: ONBOARDING_PROGRESS_VERSION,
      current:
        recoveredStep > LLM_SETUP_STEP ? LLM_SETUP_STEP : recoveredStep,
      values,
      seedSlug:
        typeof parsed.seedSlug === "string" ? parsed.seedSlug : null,
      customPersonas: Array.isArray(parsed.customPersonas)
        ? parsed.customPersonas.flatMap((item) => {
            const result = customPersonaDraftSchema.safeParse(item);
            return result.success ? [result.data] : [];
          })
        : [],
      personaCreationDraft: creationDraftSchema.safeParse(parsed.personaCreationDraft).data ?? null,
      personaPreviewRoute: isPersonaPreviewRoute(parsed.personaPreviewRoute)
        ? parsed.personaPreviewRoute
        : "picker",
      firstContextPluginIds: Array.isArray(parsed.firstContextPluginIds)
        ? parsed.firstContextPluginIds.filter(
            (pluginId): pluginId is string =>
              typeof pluginId === "string",
          )
        : [],
      firstContextCountsByPluginId: normalizeCounts(
        parsed.firstContextCountsByPluginId,
      ),
      firstContextSourceNamesByPluginId: normalizePluginStrings(
        parsed.firstContextSourceNamesByPluginId,
      ),
      firstContextConnectionIdsByPluginId: normalizePluginStrings(
        parsed.firstContextConnectionIdsByPluginId,
      ),
      firstContextProgress: normalizeFirstContextProgress(
        parsed.firstContextProgress,
      ),
    };
  } catch {
    return fallback;
  }
}

export function onboardingProgressReducer(
  state: OnboardingProgressState,
  action: OnboardingProgressAction,
): OnboardingProgressState {
  return {
    ...state,
    ...action.progress,
    version: ONBOARDING_PROGRESS_VERSION,
  };
}

interface UseOnboardingProgressOptions {
  storageKey: string;
  initialConfig: SystemConfig;
}

export function useOnboardingProgress({
  storageKey,
  initialConfig,
}: UseOnboardingProgressOptions) {
  const [state, dispatch] = useReducer(
    onboardingProgressReducer,
    initialConfig,
    (config) => {
      const sanitized = sanitizeOnboardingProgressStorage(storageKey);
      const restored = restoreOnboardingProgress(
        sanitized,
        config,
        localStorage.getItem("magi_language"),
      );
      if (sanitized) {
        centerLocalStorage().setItem(storageKey, serializeOnboardingProgress(restored));
      }
      return restored;
    },
  );
  const stateRef = useRef(state);
  stateRef.current = state;

  const save = useCallback(
    (progress: SaveOnboardingProgress): OnboardingProgressState => {
      const action: OnboardingProgressAction = { type: "save", progress };
      const nextState = onboardingProgressReducer(stateRef.current, action);
      stateRef.current = nextState;
      dispatch(action);
      centerLocalStorage().setItem(storageKey, serializeOnboardingProgress(nextState));
      return nextState;
    },
    [storageKey],
  );

  const clear = useCallback(() => {
    centerLocalStorage().removeItem(storageKey);
  }, [storageKey]);

  return { state, stateRef, save, clear };
}
