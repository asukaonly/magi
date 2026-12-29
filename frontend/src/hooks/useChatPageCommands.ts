import { asEventHandler } from '@/utils/as-event-handler';
import { getErrorMessage } from '@/utils/error-handler';
import React, { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useChatComposerController } from '@/hooks/useChatComposerController';
import { useChatSessionLifecycle } from '@/hooks/useChatSessionLifecycle';
import { useChatExecutionControls } from '@/hooks/useChatExecutionControls';
import { useChatInlineSkillSend } from '@/hooks/useChatInlineSkillSend';
import { useConversationStore } from '@/stores';
import { useContextUsageStore } from '@/stores/context-usage';
import { useDelegationsStore } from '@/stores/delegations-store';
import { useChatComposerMentions } from '@/hooks/useChatComposerMentions';
import { useChatComposerCommands, type SlashInternalAction } from '@/hooks/useChatComposerCommands';
import { commandsApi, messagesApi, type CommandDescriptor, type SkillCommandDescriptor } from '@/api';
import { DEFAULT_USER_ID } from '@/constants';
import { dispatchAppEvent } from '@/constants/events';
import {
  captureBrowserContentGeneration,
  isBrowserContentGenerationCurrent,
} from '@/lib/browserContentGeneration';
import { clearPersistedChatRetriesForSession } from '@/hooks/chatRetryLifecycle';
import {
  activateRealtimeChatSession,
  retireRealtimeChatDelegations,
  retireRealtimeChatHistory,
  retireRealtimeChatMessageIds,
  retireRealtimeChatTurns,
} from '@/realtime/chat-projection-retirement';
import { toast } from 'sonner';
import { ChatTurnAdmissionCoordinator } from '@/hooks/chatTurnAdmission';

type CommandOptions =
  Pick<ReturnType<typeof useConversationStore.getState>, 'clearSessionHistory' | 'setCurrentSessionId'> &
  Pick<ReturnType<typeof useChatSessionLifecycle>, 'clearSessionLifecycleState' | 'allowInterjection'> &
  Pick<ReturnType<typeof useChatComposerController>, 'clearPendingResponseTurn' | 'clearHistoryBoundDraftState' |
    'clearRetryableSendsForSession' | 'feedbackDraft' | 'setInputValue' | 'recordSelection'> &
  Pick<ReturnType<typeof useChatExecutionControls>, 'requestRunCancel'> &
  Pick<ReturnType<typeof useChatInlineSkillSend>, 'runSkillExpansion'> & {
    currentSessionId: string | null;
    currentWorkspacePath?: string | null;
    activeCancelableTurnId: string | null;
    resetTraceDrawer: () => void;
    clearInlineSkillRetriesForSession: (sessionId: string) => void;
    turnAdmissionCoordinatorRef: React.RefObject<ChatTurnAdmissionCoordinator | null>;
    composerTextareaRef: React.RefObject<HTMLTextAreaElement | null>;
    activePendingAsk: boolean;
    activeFirstContextQuestion: boolean;
    mentions: ReturnType<typeof useChatComposerMentions>;
  };

export function useChatPageCommands({
  turnAdmissionCoordinatorRef, clearSessionHistory, clearSessionLifecycleState,
  clearRetryableSendsForSession, clearInlineSkillRetriesForSession, clearPendingResponseTurn,
  currentSessionId, clearHistoryBoundDraftState, resetTraceDrawer, setCurrentSessionId,
  allowInterjection, activeCancelableTurnId, requestRunCancel, runSkillExpansion,
  currentWorkspacePath, setInputValue, composerTextareaRef, activePendingAsk, activeFirstContextQuestion,
  feedbackDraft, mentions, recordSelection,
}: CommandOptions) {
  const { t } = useTranslation('app');
  const [toolDialogDescriptor, setToolDialogDescriptor] = useState<CommandDescriptor | null>(null);
  React.useEffect(() => {
    setToolDialogDescriptor(null);
  }, [currentSessionId, currentWorkspacePath]);

  const [skillDialogDescriptor, setSkillDialogDescriptor] = useState<SkillCommandDescriptor | null>(null);
  const [clearHistorySessionId, setClearHistorySessionId] = useState<string | null>(null);
  const [clearHistoryLoading, setClearHistoryLoading] = useState(false);
  const [clearHistoryError, setClearHistoryError] = useState<string | null>(null);
  const clearHistoryInFlightRef = useRef(false);

  const handleConfirmClearHistory = React.useCallback(async () => {
    const targetSessionId = String(clearHistorySessionId || '').trim();
    if (!targetSessionId || clearHistoryInFlightRef.current) return;

    const contentGeneration = captureBrowserContentGeneration();
    const operationIsCurrent = () => (
      isBrowserContentGenerationCurrent(contentGeneration)
    );
    clearHistoryInFlightRef.current = true;
    setClearHistoryLoading(true);
    setClearHistoryError(null);
    let cleanupPending = false;
    try {
      const admission = await turnAdmissionCoordinatorRef.current!.runExclusive(
        targetSessionId,
        async () => {
          const result = await messagesApi.clearHistory(
            DEFAULT_USER_ID,
            targetSessionId,
          );
          if (!operationIsCurrent()) {
            return;
          }
          if (!result.success) {
            throw new Error('Clear history request was not completed');
          }
          if (String(result.session_id || '').trim() !== targetSessionId) {
            throw new Error('Clear history request returned another session');
          }
          cleanupPending = result.cleanup_pending;
          retireRealtimeChatMessageIds(
            targetSessionId,
            result.cleared_message_ids,
          );
          retireRealtimeChatTurns(
            targetSessionId,
            result.cleared_turn_ids,
          );
          retireRealtimeChatHistory(
            targetSessionId,
            useConversationStore.getState().messagesBySession[targetSessionId] || [],
          );
          useContextUsageStore.getState().clear(targetSessionId);
          retireRealtimeChatDelegations(
            targetSessionId,
            Object.keys(
              useDelegationsStore.getState().delegationsBySession[targetSessionId]
              || {},
            ),
          );
          useDelegationsStore.getState().clearSession(targetSessionId);
          clearSessionHistory(targetSessionId);
          clearSessionLifecycleState(targetSessionId);
          clearPersistedChatRetriesForSession(targetSessionId);
          clearRetryableSendsForSession(targetSessionId);
          clearInlineSkillRetriesForSession(targetSessionId);
          clearPendingResponseTurn({ sessionId: targetSessionId });
          if (currentSessionId === targetSessionId) {
            clearHistoryBoundDraftState();
            resetTraceDrawer();
          }
          dispatchAppEvent.chatHistoryCleared(targetSessionId);
        },
      );
      if (!operationIsCurrent()) {
        return;
      }
      if (!admission.entered) {
        throw new Error('Clear history admission was not completed');
      }
      setClearHistorySessionId(null);
      if (cleanupPending) {
        toast.warning(t('chat.clearHistoryDialog.cleanupPending'));
      } else {
        toast.success(t('chat.clearHistoryDialog.success'));
      }
    } catch {
      if (operationIsCurrent()) {
        const message = t('chat.clearHistoryDialog.error');
        setClearHistoryError(message);
        toast.error(message);
      }
    } finally {
      clearHistoryInFlightRef.current = false;
      setClearHistoryLoading(false);
    }
  }, [
    clearHistorySessionId,
    turnAdmissionCoordinatorRef,
    clearPendingResponseTurn,
    clearInlineSkillRetriesForSession,
    clearRetryableSendsForSession,
    clearSessionLifecycleState,
    clearSessionHistory,
    clearHistoryBoundDraftState,
    currentSessionId,
    resetTraceDrawer,
    t,
  ]);

  const handleInternalCommand = React.useCallback(
    async (action: SlashInternalAction) => {
      const contentGeneration = captureBrowserContentGeneration();
      const operationIsCurrent = () => (
        isBrowserContentGenerationCurrent(contentGeneration)
      );
      try {
        if (action === 'clear') {
          if (!currentSessionId) {
            toast.warning(t('chat.sessionRequired'));
            return;
          }
          setClearHistoryError(null);
          setClearHistorySessionId(currentSessionId);
          return;
        }
        if (action === 'new-session') {
          const created = await messagesApi.createNewSession(DEFAULT_USER_ID);
          if (!operationIsCurrent()) {
            return;
          }
          const newId = created?.session_id ?? null;
          if (newId) {
            activateRealtimeChatSession(newId);
            setCurrentSessionId(String(newId));
            toast.success(t('chat.sessionSwitched'));
          }
          return;
        }
        if (action === 'cancel') {
          if (!allowInterjection || !activeCancelableTurnId) {
            return;
          }
          await requestRunCancel(activeCancelableTurnId);
          return;
        }
        if (action === 'help') {
          const list = await commandsApi.list();
          if (!operationIsCurrent()) {
            return;
          }
          const lines = list
            .filter((command) => (
              (command.visibility ?? 'composer') === 'composer'
              && (
                command.name !== 'cancel'
                || (allowInterjection && Boolean(activeCancelableTurnId))
              )
            ))
            .map((command) => `/${command.name} — ${command.description}`)
            .join('\n');
          toast.message('Commands', {
            description: lines || t('chat.commands.empty', { defaultValue: 'No matching commands.' }),
          });
        }
      } catch (exc) {
        if (operationIsCurrent()) {
          toast.error(getErrorMessage(exc) ?? String(exc));
        }
      }
    },
    [
      activeCancelableTurnId,
      allowInterjection,
      currentSessionId,
      requestRunCancel,
      setCurrentSessionId,
      t,
    ],
  );

  const handleToolPicked = React.useCallback((descriptor: CommandDescriptor) => {
    setToolDialogDescriptor(descriptor);
  }, []);

  const handleSkillPicked = React.useCallback(
    async (descriptor: SkillCommandDescriptor) => {
      // If the skill declares no argument_hint, expand immediately and submit.
      // Otherwise open a small dialog so the user can fill them in.
      if (!descriptor.argument_hint) {
        try {
          const outcome = await runSkillExpansion(descriptor, '');
          if (outcome.kind === 'not_sent') {
            toast.warning(outcome.message);
          }
        } catch (exc) {
          toast.error(getErrorMessage(exc) ?? String(exc));
        }
      } else {
        setSkillDialogDescriptor(descriptor);
      }
    },
    [runSkillExpansion],
  );

  const handleRunTool = React.useCallback(
    async (
      descriptor: CommandDescriptor, args: Record<string, unknown>, invocationText: string, key: string,
    ) => {
      if (!currentSessionId) {
        throw new Error(t('chat.sessionRequired'));
      }
      const generation = captureBrowserContentGeneration();
      const result = await commandsApi.run({
        idempotency_key: key,
        user_id: DEFAULT_USER_ID,
        session_id: currentSessionId,
        tool_name: descriptor.name,
        arguments: args,
        invocation_text: invocationText,
        workspace_path: currentWorkspacePath ?? null,
      });
      if (isBrowserContentGenerationCurrent(generation) && !result.success && result.error) {
        toast.error(result.error);
      }
    },
    [currentWorkspacePath, currentSessionId, t],
  );

  const commands = useChatComposerCommands({
    setInputValue,
    textareaRef: composerTextareaRef,
    allowInlineSkills: !activePendingAsk && !activeFirstContextQuestion && !recordSelection,
    allowMessageModifiers: !activePendingAsk && !feedbackDraft,
    allowCancelAction: allowInterjection && Boolean(activeCancelableTurnId),
    onPickInternal: handleInternalCommand,
    onPickTool: handleToolPicked,
    onPickSkill: asEventHandler(handleSkillPicked),
  });

  const handleInputChangeWithMentions = React.useCallback(
    (next: string) => {
      setInputValue(next);
      if (feedbackDraft) {
        return;
      }
      mentions.onValueChange(next);
      commands.onValueChange(next);
    },
    [commands, mentions, feedbackDraft, setInputValue],
  );
  return {
    handleInputChangeWithMentions, commands, toolDialogDescriptor, setToolDialogDescriptor,
    handleRunTool, skillDialogDescriptor, setSkillDialogDescriptor, clearHistorySessionId,
    clearHistoryLoading, clearHistoryError, setClearHistorySessionId, setClearHistoryError, handleConfirmClearHistory,
  };
}
