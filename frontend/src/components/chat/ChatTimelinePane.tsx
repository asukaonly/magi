import type { ReactNode, RefObject } from 'react';
import { memo, useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { projectChatTimelineRow, type TurnExecutionControlState } from '@/domain/chat/presentation';
import { isPendingRunState, isUnsuccessfulAssistantOutcome } from '@/domain/chat/run-state';
import type { ChatTimelineMessage, ChatTimelineReplyPreview, NormalizedExecutionTraceSummary } from '@/domain/chat/state';
import type { LabelPopoverState, MessageContextMenuState } from '@/hooks/useChatMessageOverlays';
import type { RecallFeedbackDraftInput } from '@/domain/chat/recall-feedback';
import { ChatMessageContextMenuOverlay } from './ChatMessageContextMenuOverlay';
import { PendingAssistantBubble } from './PendingAssistantBubble';
import { StatusTimelineRow } from './StatusTimelineRow';
import type {
  TimelineAssistantIdentity,
  TimelineAssistantPersona,
  TimelineExecutionBindings,
  TranscriptTimelineInteractions,
} from './TimelineRowShared';
import { TranscriptTimelineRow } from './TranscriptTimelineRow';

type RenderableTimelineMessage = ReturnType<typeof projectChatTimelineRow>;

const executionPlaceholderPriority = (projectedMessage: RenderableTimelineMessage): number => {
  if (projectedMessage.surface === 'runtime_status') {
    if (isUnsuccessfulAssistantOutcome(projectedMessage.message)) return 3;
    return projectedMessage.executionProgress ? 1 : 0;
  }
  if (
    projectedMessage.surface === 'transcript'
    && projectedMessage.message.messageKind === 'assistant_interim'
    && projectedMessage.transcript.executionProgress
  ) {
    return 2;
  }
  return 0;
};

const shouldPinExecutionPlaceholderToTail = (projectedMessage: RenderableTimelineMessage): boolean => {
  if (projectedMessage.surface === 'transcript'
    && !projectedMessage.message.streaming
    && projectedMessage.message.messageKind !== 'assistant_interim') return false;
  const turnId = String(projectedMessage.message.turnId || '').trim();
  if (!turnId) {
    return false;
  }
  const executionProgress = projectedMessage.surface === 'runtime_status'
    ? projectedMessage.executionProgress
    : projectedMessage.surface === 'transcript'
      ? projectedMessage.transcript.executionProgress
      : null;
  return Boolean(
    executionProgress
    && isPendingRunState(executionProgress.executionState),
  );
};

type ChatTimelinePaneProps = {
  messages: ChatTimelineMessage[];
  assistantName: string;
  assistantAvatar: string;
  assistantPersonas: Record<string, TimelineAssistantPersona>;
  currentSessionId: string | null;
  shouldReduceMotion: boolean;
  summaries: Record<string, NormalizedExecutionTraceSummary>;
  executionControlByTurnId: Record<string, TurnExecutionControlState>;
  cancellingTurnIds: string[];
  detachingTurnIds: string[];
  labelPopoverState: LabelPopoverState | null;
  labelPopoverDraft: string;
  labelPopoverRef: RefObject<HTMLDivElement>;
  messageContextMenu: MessageContextMenuState | null;
  messageContextMenuRef: RefObject<HTMLDivElement>;
  messagesEndRef?: RefObject<HTMLDivElement>;
  replyFeedback?: ReactNode;
  timelineRef: RefObject<HTMLDivElement>;
  timelineContentRef: RefObject<HTMLDivElement>;
  /**
   * True while a turn is in flight — set after the user sends and cleared when
   * the assistant turn completes. Used to decide whether to render the
   * PendingAssistantBubble (only shows when waiting AND no assistant row
   * has appeared yet for the latest turn — see ``showPendingBubble`` below).
   */
  waitingForReply: boolean;
  historyReadState?: { checkedAt: number; stale: boolean; hasMore: boolean };
  loadingOlderHistory?: boolean;
  onLoadOlderHistory?: () => void;
  onSetReplyTarget: (reply: ChatTimelineReplyPreview | null) => void;
  onOpenImagePreview: (payload: { name: string; url: string }) => void;
  onOpenTraceDrawer: (turnId: string) => void;
  onRequestRunCancel: (turnId: string) => void;
  onRequestRunDetach: (turnId: string) => void;
  onCloseLabelPopover: () => void;
  onCloseMessageContextMenu: () => void;
  onOpenLabelPopover: (messageId: string, position: { x: number; y: number }) => void;
  onOpenMessageContextMenu: (message: ChatTimelineMessage, position: { x: number; y: number }) => void;
  onApplyLabelToMessage: (message: ChatTimelineMessage, nextLabel: { kind: string; text: string }) => void;
  onLabelDraftChange: (value: string) => void;
  onLabelDraftCompositionStart: () => void;
  onLabelDraftCompositionEnd: (value: string) => void;
  onCopyMessage: (message: ChatTimelineMessage, mode: 'markdown' | 'plain') => void;
  onDeleteMessage: (message: ChatTimelineMessage) => void;
  recallFeedbackDisabled: boolean;
  onStartRecallFeedback: (draft: RecallFeedbackDraftInput) => void;
};

export const ChatTimelinePane = memo(function ChatTimelinePane({
  messages,
  assistantName,
  assistantAvatar,
  assistantPersonas,
  currentSessionId,
  shouldReduceMotion,
  summaries,
  executionControlByTurnId,
  cancellingTurnIds,
  detachingTurnIds,
  labelPopoverState,
  labelPopoverDraft,
  labelPopoverRef,
  messageContextMenu,
  messageContextMenuRef,
  messagesEndRef,
  replyFeedback,
  timelineRef,
  timelineContentRef,
  waitingForReply,
  historyReadState,
  loadingOlderHistory,
  onLoadOlderHistory,
  onSetReplyTarget,
  onOpenImagePreview,
  onOpenTraceDrawer,
  onRequestRunCancel,
  onRequestRunDetach,
  onCloseLabelPopover,
  onCloseMessageContextMenu,
  onOpenLabelPopover,
  onOpenMessageContextMenu,
  onApplyLabelToMessage,
  onLabelDraftChange,
  onLabelDraftCompositionStart,
  onLabelDraftCompositionEnd,
  onCopyMessage,
  onDeleteMessage,
  recallFeedbackDisabled,
  onStartRecallFeedback,
}: ChatTimelinePaneProps) {
  const { t } = useTranslation('app');
  const assistant = useMemo<TimelineAssistantIdentity>(() => ({
    name: assistantName, avatar: assistantAvatar, personas: assistantPersonas,
  }), [assistantName, assistantAvatar, assistantPersonas]);
  const execution = useMemo<TimelineExecutionBindings>(() => ({
    onOpenTraceDrawer, onRequestRunCancel, onRequestRunDetach,
  }), [onOpenTraceDrawer, onRequestRunCancel, onRequestRunDetach]);
  const lastAssistantId = useMemo(() => {
    for (let i = messages.length - 1; i >= 0; i -= 1) {
      if (messages[i].role === 'assistant') {
        return messages[i].id;
      }
    }
    return null;
  }, [messages]);
  const finalizedTurnIds = useMemo(() => {
    const ids = new Set<string>();
    for (const message of messages) {
      if (message.role !== 'assistant' || message.kind !== 'assistant' || isUnsuccessfulAssistantOutcome(message)) {
        continue;
      }
      const turnId = String(message.turnId || '').trim();
      if (!turnId) {
        continue;
      }
      const messageKind = String(message.messageKind || '').trim();
      if (messageKind === 'assistant_interim') {
        continue;
      }
      ids.add(turnId);
    }
    return ids;
  }, [messages]);
  const correctedMessageIds = useMemo(() => {
    const ids = new Set<string>();
    for (const message of messages) {
      const targetMessageId = String(message.payload?.corrects_message_id || '').trim();
      if (targetMessageId) {
        ids.add(targetMessageId);
      }
    }
    return ids;
  }, [messages]);
  const projectionCache = useMemo(() => new WeakMap<ChatTimelineMessage, {
    inputs: readonly unknown[];
    projected: RenderableTimelineMessage;
  }>(), []);
  const projectedMessages = useMemo(() => {
    const interimByTurnId = new Map<string, ChatTimelineMessage[]>();
    for (const message of messages) {
      if (message.messageKind !== 'assistant_interim' || !message.turnId || !message.content.trim()) continue;
      const interim = interimByTurnId.get(message.turnId) ?? [];
      interim.push(message);
      interimByTurnId.set(message.turnId, interim);
    }
    const projected = messages.map(message => {
      const turn = String(message.turnId || '').trim();
      const interim = message.role === 'assistant' && message.messageKind !== 'assistant_interim'
        ? interimByTurnId.get(turn) : undefined;
      const inputs = [summaries[turn], executionControlByTurnId[turn], cancellingTurnIds.includes(turn),
        detachingTurnIds.includes(turn), finalizedTurnIds.has(turn), ...(interim ?? [])];
      const previous = projectionCache.get(message);
      if (previous && previous.inputs.length === inputs.length && inputs.every((input, i) => input === previous.inputs[i])) {
        return previous.projected;
      }
      const withInterim = interim ? { ...message, runtimeStatuses: [
        ...interim.map(item => ({ source: 'assistant_interim', content: item.content })),
        ...(message.runtimeStatuses ?? []),
      ] } : message;
      const row = projectChatTimelineRow(withInterim, {
        summaries, executionControlByTurnId, cancellingTurnIds, detachingTurnIds, finalizedTurnIds,
      });
      projectionCache.set(message, { inputs, projected: row });
      return row;
    });
    const canonicalPlaceholderByTurnId = new Map<string, {
      index: number;
      priority: number;
    }>();

    projected.forEach((projectedMessage, index) => {
      const priority = executionPlaceholderPriority(projectedMessage);
      const turnId = String(projectedMessage.message.turnId || '').trim();
      if (!turnId || priority === 0) {
        return;
      }
      const current = canonicalPlaceholderByTurnId.get(turnId);
      if (!current || priority >= current.priority) {
        canonicalPlaceholderByTurnId.set(turnId, { index, priority });
      }
    });

    const regular: RenderableTimelineMessage[] = [];
    const tailPlaceholders: RenderableTimelineMessage[] = [];

    projected.forEach((projectedMessage, index) => {
      const projectedTurnId = String(projectedMessage.message.turnId || '').trim();
      if ((projectedMessage.surface === 'runtime_status' || projectedMessage.message.messageKind === 'assistant_interim')
        && projectedTurnId && finalizedTurnIds.has(projectedTurnId)) {
        return;
      }
      const placeholderPriority = executionPlaceholderPriority(projectedMessage);
      if (
        projectedTurnId
        && placeholderPriority > 0
        && canonicalPlaceholderByTurnId.get(projectedTurnId)?.index !== index
      ) {
        return;
      }

      if (shouldPinExecutionPlaceholderToTail(projectedMessage)) {
        tailPlaceholders.push(projectedMessage);
      } else {
        regular.push(projectedMessage);
      }
    });

    return [...regular, ...tailPlaceholders];
  }, [cancellingTurnIds, detachingTurnIds, executionControlByTurnId, finalizedTurnIds, messages, summaries, projectionCache]);
  /**
   * Show the typing-indicator bubble only when a turn is genuinely in flight
   * AND no assistant row has materialised yet for that turn. The bubble
   * disappears as soon as the first ``chat_message_upserted`` lands and the
   * assistant message row joins ``messages`` — at that point the streaming
   * bubble takes over the visual job. We scan the tail of ``messages`` so we
   * cheaply distinguish "user just sent, waiting on LLM" from "assistant
   * already streaming/finalised". Runtime-status rows are ignored: their
   * presence doesn't mean a real reply has started.
   */
  const showPendingBubble = useMemo(() => {
    if (!waitingForReply) {
      return false;
    }
    for (let i = messages.length - 1; i >= 0; i -= 1) {
      const msg = messages[i];
      if (msg.role === 'assistant') {
        return false;
      }
      if (msg.role === 'user') {
        return true;
      }
    }
    return false;
  }, [messages, waitingForReply]);

  const openingOnly = !historyReadState?.hasMore && (messages.length === 0 || (
    messages.length === 1 && messages[0].role === 'assistant' && !waitingForReply
    && (messages[0].turnId?.startsWith('turn_bs_') || messages[0].turnId === 'bootstrap-init-pending')
  ));

  const transcriptInteractions = useMemo<TranscriptTimelineInteractions>(() => ({
    labelPopoverState: null, labelPopoverDraft: '',
    currentSessionId,
    labelPopoverRef,
    onSetReplyTarget,
    onOpenImagePreview,
    onCloseLabelPopover,
    onCloseMessageContextMenu,
    onOpenLabelPopover,
    onOpenMessageContextMenu,
    onApplyLabelToMessage,
    onLabelDraftChange,
    onLabelDraftCompositionStart,
    onLabelDraftCompositionEnd,
    recallFeedbackDisabled,
    onStartRecallFeedback,
  }), [
    currentSessionId, labelPopoverRef, onSetReplyTarget, onOpenImagePreview,
    onCloseLabelPopover, onCloseMessageContextMenu, onOpenLabelPopover, onOpenMessageContextMenu,
    onApplyLabelToMessage, onLabelDraftChange, onLabelDraftCompositionStart, onLabelDraftCompositionEnd,
    recallFeedbackDisabled, onStartRecallFeedback,
  ]);
  const activeInteractions = useMemo(() => ({
    ...transcriptInteractions, labelPopoverState, labelPopoverDraft,
  }), [transcriptInteractions, labelPopoverState, labelPopoverDraft]);

  return (
    <div
      ref={timelineRef}
      className="min-h-0 flex-1 overflow-y-auto px-4 py-6 scrollbar-thin scrollbar-thumb-[hsl(var(--border)/0.58)] scrollbar-track-transparent"
    >
      <ChatMessageContextMenuOverlay
        messageContextMenu={messageContextMenu}
        messageContextMenuRef={messageContextMenuRef}
        onSetReplyTarget={onSetReplyTarget}
        onCloseMessageContextMenu={onCloseMessageContextMenu}
        onCopyMessage={onCopyMessage}
        onDeleteMessage={onDeleteMessage}
      />
      <div ref={timelineContentRef} className={cn('mx-auto flex w-full max-w-[760px] flex-col px-2', openingOnly && 'pt-[clamp(1.5rem,12vh,7rem)]')}>
        {historyReadState?.stale ? (
          <p role="status" className="mb-3 text-center text-xs text-muted-foreground">
            {t('chat.cachedHistory', { time: new Date(historyReadState.checkedAt).toLocaleString() })}
          </p>
        ) : null}
        {historyReadState?.hasMore ? (
          <Button variant="ghost" className="mb-3 self-center" disabled={loadingOlderHistory} onClick={onLoadOlderHistory}>
            {t(loadingOlderHistory ? 'chat.loadingOlderHistory' : 'chat.loadOlderHistory')}
          </Button>
        ) : null}
        {projectedMessages.map((projectedMessage, index) => {
          const prev = index > 0 ? projectedMessages[index - 1] : null;
          const next = index < projectedMessages.length - 1 ? projectedMessages[index + 1] : null;
          const currentPersonaKey = String(projectedMessage.message.personaId || '').trim();
          const isLastAssistant = projectedMessage.message.id === lastAssistantId;
          const isGroupedContinuation = Boolean(
            projectedMessage.surface === 'transcript'
            && projectedMessage.message.role === 'assistant'
            && prev?.surface === 'transcript'
            && prev.message.role === 'assistant'
            && String(prev.message.personaId || '').trim() === currentPersonaKey,
          );
          const isGroupedWithNext = Boolean(
            projectedMessage.surface === 'transcript'
            && projectedMessage.message.role === 'assistant'
            && next?.surface === 'transcript'
            && next.message.role === 'assistant'
            && String(next.message.personaId || '').trim() === currentPersonaKey,
          );
          return (
            <div key={projectedMessage.message.id} data-chat-history-row className="flow-root min-w-0">
              {projectedMessage.surface !== 'transcript' ? (
                <StatusTimelineRow
                  projectedMessage={projectedMessage}
                  assistant={assistant}
                  shouldReduceMotion={shouldReduceMotion}
                  execution={execution}
                />
              ) : (
                <TranscriptTimelineRow
                  projectedMessage={projectedMessage}
                  assistant={assistant}
                  shouldReduceMotion={shouldReduceMotion}
                  execution={execution}
                  interactions={labelPopoverState && labelPopoverState.messageId === projectedMessage.message.messageId ? activeInteractions : transcriptInteractions}
                  isLastAssistant={isLastAssistant}
                  replyFeedback={isLastAssistant ? replyFeedback : null}
                  isGroupedContinuation={isGroupedContinuation}
                  isGroupedWithNext={isGroupedWithNext}
                  isCorrected={correctedMessageIds.has(
                    String(projectedMessage.message.messageId || projectedMessage.message.id),
                  )}
                />
              )}
            </div>
          );
        })}

        {showPendingBubble && (
          <PendingAssistantBubble
            assistantName={assistantName}
            assistantAvatar={assistantAvatar}
            shouldReduceMotion={shouldReduceMotion}
          />
        )}

        <div ref={messagesEndRef} />
      </div>
    </div>
  );
});
