import { createStableId } from "@/components/personality/authoring/personaCreationModel";
import { useCallback, useEffect, useMemo, useReducer, useRef } from "react";
import { useTranslation } from "react-i18next";
import {
  streamChatPreview,
  type ChatPreviewRequest,
  type PreviewTurn,
} from "../../../api/modules/chatPreview";
import type { CommunicationLanguage, LanguageCode, LLMConfig } from "../../../api/modules/config";
import {
  buildPreviewHistory,
  PREVIEW_GUIDANCE_USER_TURN_COUNT,
  splitPreviewReply,
  type PreviewDisplayTurn,
  type RailItem,
  type TranscriptMap,
} from "./personaPreviewModel";
import { runPersonaAdjustment } from "./personaAdjustmentFlow";
import type { PersonaDraftRegistry } from "./usePersonaDraftRegistry";

interface ConversationState {
  transcripts: TranscriptMap;
  draft: string;
  busy: boolean;
  adjustmentDraft: string;
  adjusting: boolean;
  adjustmentError: string | null;
}

type ConversationAction =
  | { type: "setDraft"; value: string }
  | { type: "setBusy"; value: boolean }
  | { type: "setAdjustmentDraft"; value: string }
  | { type: "setAdjusting"; value: boolean }
  | { type: "setAdjustmentError"; value: string | null }
  | {
      type: "updateTranscripts";
      update: (current: TranscriptMap) => TranscriptMap;
    };

const INITIAL_STATE: ConversationState = {
  transcripts: {},
  draft: "",
  busy: false,
  adjustmentDraft: "",
  adjusting: false,
  adjustmentError: null,
};

function conversationReducer(
  state: ConversationState,
  action: ConversationAction,
): ConversationState {
  switch (action.type) {
    case "setDraft":
      return { ...state, draft: action.value };
    case "setBusy":
      return { ...state, busy: action.value };
    case "setAdjustmentDraft":
      return { ...state, adjustmentDraft: action.value };
    case "setAdjusting":
      return { ...state, adjusting: action.value };
    case "setAdjustmentError":
      return { ...state, adjustmentError: action.value };
    case "updateTranscripts":
      return {
        ...state,
        transcripts: action.update(state.transcripts),
      };
  }
}

interface UsePersonaPreviewConversationOptions {
  activeSeed: string | null;
  activeItem?: RailItem;
  disabled: boolean;
  locale: LanguageCode;
  communicationLanguage: CommunicationLanguage;
  llmConfig?: LLMConfig;
  registry: PersonaDraftRegistry;
}

export function usePersonaPreviewConversation({
  activeSeed,
  activeItem,
  disabled,
  locale,
  communicationLanguage,
  llmConfig,
  registry,
}: UsePersonaPreviewConversationOptions) {
  const { t } = useTranslation("onboarding");
  const [state, dispatch] = useReducer(conversationReducer, INITIAL_STATE);
  const stateRef = useRef(state);
  stateRef.current = state;
  const mountedRef = useRef(true);
  const sendInFlightRef = useRef(false);
  const adjustmentInFlightRef = useRef(false);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const updateTranscripts = useCallback(
    (update: (current: TranscriptMap) => TranscriptMap) => {
      if (!mountedRef.current) return;
      dispatch({ type: "updateTranscripts", update });
    },
    [],
  );

  const appendTurn = useCallback(
    (seedSlug: string, turn: PreviewDisplayTurn) => {
      updateTranscripts((current) => {
        const list = current[seedSlug] ?? [];
        return { ...current, [seedSlug]: [...list, turn] };
      });
    },
    [updateTranscripts],
  );

  const deliverReply = useCallback(
    async (seed: string, streamGroupId: string, request: ChatPreviewRequest) => {
      const replace = (turns: PreviewDisplayTurn[], reactionEmoji?: string) => {
        updateTranscripts((current) => {
          const list = current[seed] ?? [];
          const first = list.findIndex((turn) => turn.streamGroupId === streamGroupId);
          if (first < 0) return current;

          const before = list.slice(0, first);
          if (!turns.length && before[before.length - 1]?.kind === "revision-divider") {
            before.pop();
          }
          if (reactionEmoji) {
            for (let i = before.length - 1; i >= 0; i -= 1) {
              if (before[i].role === "user") {
                before[i] = { ...before[i], reactionEmoji };
                break;
              }
            }
          }
          return {
            ...current,
            [seed]: [
              ...before,
              ...turns,
              ...list.slice(first).filter((turn) => turn.streamGroupId !== streamGroupId),
            ],
          };
        });
      };

      let text = "";
      try {
        for await (const chunk of streamChatPreview(request)) {
          if (!mountedRef.current) return;
          if (typeof chunk !== "string") {
            replace([], chunk.reactionEmoji);
            return;
          }
          text += chunk;
          const segments = splitPreviewReply(text);
          if (segments.length) {
            replace(segments.map((content) => ({ role: "assistant", content, streamGroupId })));
          }
        }
        if (!text.trim()) replace([]);
      } catch {
        replace([{ role: "assistant", kind: "error", content: t("personaPreview.replyFailed") }]);
      }
    },
    [t, updateTranscripts],
  );

  const activeTranscript = useMemo(
    () => (activeSeed ? state.transcripts[activeSeed] ?? [] : []),
    [activeSeed, state.transcripts],
  );
  const userTurnCount = activeTranscript.filter(
    (turn) => turn.role === "user",
  ).length;
  const showContinuationHint =
    userTurnCount >= PREVIEW_GUIDANCE_USER_TURN_COUNT;

  const send = useCallback(async () => {
    const currentState = stateRef.current;
    const message = currentState.draft.trim();
    if (
      disabled ||
      !activeSeed ||
      !activeItem ||
      !message ||
      sendInFlightRef.current ||
      adjustmentInFlightRef.current
    ) {
      return;
    }

    sendInFlightRef.current = true;
    const userTurn: PreviewTurn = { role: "user", content: message };
    const seed = activeSeed;
    const snapshotHistory = buildPreviewHistory(
      currentState.transcripts[seed] ?? [],
    );
    const personaOverride =
      activeItem?.isCustom && activeItem.config
        ? activeItem.config
        : undefined;
    const streamGroupId = createStableId();
    appendTurn(seed, userTurn);
    appendTurn(seed, { role: "assistant", content: "", streamGroupId });
    dispatch({ type: "setDraft", value: "" });
    dispatch({ type: "setBusy", value: true });

    try {
      await deliverReply(seed, streamGroupId, {
        seed_slug: personaOverride ? undefined : seed,
        locale,
        communication_language: communicationLanguage,
        persona_override: personaOverride,
        history: snapshotHistory,
        message: userTurn,
        llm_override: llmConfig,
      });
    } finally {
      sendInFlightRef.current = false;
      if (mountedRef.current) {
        dispatch({ type: "setBusy", value: false });
      }
    }
  }, [
    activeItem,
    activeSeed,
    appendTurn,
    disabled,
    llmConfig,
    locale,
    communicationLanguage,
    deliverReply,
  ]);

  const adjustActivePersona = useCallback(async () => {
    const currentState = stateRef.current;
    const instruction = currentState.adjustmentDraft.trim();
    const customDraft = activeItem?.customDraft;
    const seed = activeSeed;
    if (
      !instruction ||
      !customDraft ||
      !seed ||
      disabled ||
      sendInFlightRef.current ||
      adjustmentInFlightRef.current
    ) {
      return;
    }

    adjustmentInFlightRef.current = true;
    dispatch({ type: "setAdjusting", value: true });
    dispatch({ type: "setAdjustmentError", value: null });
    try {
      await runPersonaAdjustment({
        instruction,
        customDraft,
        seedSlug: seed,
        llmConfig,
        locale,
        communicationLanguage,
        registry,
        getTranscripts: () => stateRef.current.transcripts,
        updateTranscripts,
        deliverReply,
        onInstructionConsumed: () =>
          dispatch({ type: "setAdjustmentDraft", value: "" }),
        isActive: () => mountedRef.current,
      });
    } catch (error) {
      if (mountedRef.current) {
        dispatch({
          type: "setAdjustmentError",
          value: typeof error === "object" && error !== null && "status" in error && error.status === 422
            ? t("personaPreview.adjustment.notApplied")
            : t("personaPreview.adjustment.failed"),
        });
      }
    } finally {
      adjustmentInFlightRef.current = false;
      if (mountedRef.current) {
        dispatch({ type: "setAdjusting", value: false });
      }
    }
  }, [
    activeItem,
    activeSeed,
    disabled,
    communicationLanguage,
    llmConfig,
    locale,
    registry,
    t,
    deliverReply,
    updateTranscripts,
  ]);
  const clearTranscript = useCallback(
    (seedSlug: string) => {
      updateTranscripts((current) => {
        if (!(seedSlug in current)) return current;
        const next = { ...current };
        delete next[seedSlug];
        return next;
      });
    },
    [updateTranscripts],
  );

  return {
    transcripts: state.transcripts,
    activeTranscript,
    draft: state.draft,
    busy: state.busy,
    adjustmentDraft: state.adjustmentDraft,
    adjusting: state.adjusting,
    adjustmentError: state.adjustmentError,
    showContinuationHint,
    setDraft: (value: string) => dispatch({ type: "setDraft", value }),
    setAdjustmentDraft: (value: string) =>
      dispatch({ type: "setAdjustmentDraft", value }),
    send,
    adjustActivePersona,
    clearTranscript,
  };
}

export type PersonaPreviewConversationController = ReturnType<
  typeof usePersonaPreviewConversation
>;
