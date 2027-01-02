import { composerFrameClass } from './chat-styles';
import type { ClipboardEventHandler, KeyboardEventHandler, ReactNode, Ref } from 'react';
import { ArrowUp, Loader2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/utils';
import { SessionSafetyControl } from '@/components/control';
import { useContextUsageStore } from '@/stores/context-usage';
import type { ChatTimelineReplyPreview } from '@/domain/chat/state';
import type { ChatFeedbackDraft, ReplyFeedbackScope } from '@/domain/chat/reply-feedback';
import { ComposerReplyFeedback } from './ComposerReplyFeedback';
import {
  ComposerAttachmentMenu,
  type ComposerAttachmentRecordAction,
} from './ComposerAttachmentMenu';
import { ComposerDraftAttachments } from './ComposerDraftAttachments';
import { ComposerReplyPreview } from './ComposerReplyPreview';
import { ContextUsageRing } from './ContextUsageRing';
import { ComposerRecallFeedbackBanner } from './ComposerRecallFeedbackBanner';
import { ComposerCommandTextarea } from './ComposerCommandTextarea';
import {
  ComposerReasoningControl,
} from './ComposerReasoningControl';
import type { ReasoningChoice, ReasoningPreference } from '@/domain/chat/reasoning';
import type { ReasoningEffort, ReasoningOptions } from '@/api/modules/config';

type ComposerDraftAttachmentItem =
  | {
    id: string;
    kind: 'image' | 'file';
    name: string;
    size: number;
    previewUrl?: string;
  }
  | {
    id: string;
    kind: 'mcp_resource';
    name: string;
    serverId: string;
    uri: string;
  };

export type ChatComposerShellProps = {
  composerRef: Ref<HTMLDivElement>;
  textareaRef?: Ref<HTMLTextAreaElement>;
  replyTarget: ChatTimelineReplyPreview | null;
  onCancelReply: () => void;
  attachments: ComposerDraftAttachmentItem[];
  onRemoveAttachment: (attachmentId: string) => void;
  inputValue: string;
  draftSaveWarning?: 'unsaved' | 'clear_failed' | 'unavailable' | null;
  onInputChange: (value: string) => void;
  onCompositionStart: () => void;
  onCompositionEnd: () => void;
  onKeyDown: KeyboardEventHandler<HTMLTextAreaElement>;
  onPaste: ClipboardEventHandler<HTMLTextAreaElement>;
  answeringAsk?: boolean;
  choiceOnlyAsk?: boolean;
  validChoiceSelected?: boolean;
  inputPlaceholder?: string;
  attachmentsDisabled?: boolean;
  waitingForReply: boolean;
  attachmentMenuOpen: boolean;
  coreModelSupportsVision: boolean;
  coreModelContextWindow: number | null;
  onAttachmentMenuOpenChange: (open: boolean) => void;
  onPickImage: () => void;
  onPickFile: () => void;
  recordAction?: ComposerAttachmentRecordAction;
  recordSlot?: ReactNode;
  sessionId: string | null;
  sendingMessage: boolean;
  stoppingReply?: boolean;
  onPrimaryAction: () => void;
  feedbackDraft?: ChatFeedbackDraft | null;
  onReplyFeedbackScopeChange?: (scope: ReplyFeedbackScope) => void;
  onCancelFeedback?: () => void;
  onConvertRecallFeedbackToNormal?: () => void;
  reasoningPreference: ReasoningPreference;
  reasoningOptions?: ReasoningOptions | null;
  fixedEffort?: ReasoningEffort;
  onReasoningPreferenceChange: (value: ReasoningChoice) => void;
  /** Inline controls rendered directly above the textarea. */
  askAnswerSlot?: ReactNode;
  /** Picker(s) rendered absolute-positioned above the input area. */
  pickerSlot?: ReactNode;
  voiceSlot?: ReactNode;
  deliverySlot?: ReactNode;
};

export const ChatComposerShell = ({
  composerRef,
  textareaRef,
  replyTarget,
  onCancelReply,
  attachments,
  onRemoveAttachment,
  inputValue,
  draftSaveWarning = null,
  onInputChange,
  onCompositionStart,
  onCompositionEnd,
  onKeyDown,
  onPaste,
  answeringAsk = false,
  choiceOnlyAsk = false,
  validChoiceSelected = false,
  inputPlaceholder,
  attachmentsDisabled = false,
  waitingForReply,
  attachmentMenuOpen,
  coreModelSupportsVision,
  coreModelContextWindow,
  onAttachmentMenuOpenChange,
  onPickImage,
  onPickFile,
  recordAction,
  recordSlot,
  sessionId,
  sendingMessage,
  stoppingReply = false,
  onPrimaryAction,
  feedbackDraft = null,
  onReplyFeedbackScopeChange,
  onCancelFeedback,
  onConvertRecallFeedbackToNormal,
  reasoningPreference,
  reasoningOptions,
  fixedEffort,
  onReasoningPreferenceChange,
  askAnswerSlot,
  pickerSlot,
  voiceSlot,
  deliverySlot,
}: ChatComposerShellProps) => {
  const { t } = useTranslation();
  const feedbackMode = feedbackDraft !== null;
  const replyFeedback = feedbackDraft?.kind === 'reply_feedback';
  const actionLabel = replyFeedback ? t('chat.replyFeedback.send')
    : feedbackMode ? t('chat.recallFeedback.send')
      : waitingForReply ? t('chat.stop') : t('chat.send');
  const effectiveWaitingForReply = waitingForReply && !feedbackMode;
  const inputDisabled = !sessionId || effectiveWaitingForReply || choiceOnlyAsk;
  const contextSnapshot = useContextUsageStore((state) => (sessionId ? state.usage[sessionId] : undefined));
  const showContextUsage = (() => {
    if (!contextSnapshot) return false;
    const limit = contextSnapshot.threshold > 0
      ? contextSnapshot.threshold
      : contextSnapshot.inputCapacity > 0
        ? contextSnapshot.inputCapacity
        : contextSnapshot.windowSize;
    return limit > 0 && contextSnapshot.usedTokens / limit >= 0.4;
  })();
  const hasActionableContent = (
    Boolean(inputValue.trim())
    || attachments.length > 0
    || effectiveWaitingForReply
    || (choiceOnlyAsk && validChoiceSelected)
  );

  return (
    <div
      ref={composerRef}
      className={composerFrameClass}
    >
      {replyFeedback && onCancelFeedback && onReplyFeedbackScopeChange ? (
        <ComposerReplyFeedback
          draft={feedbackDraft}
          onCancel={onCancelFeedback}
          onScopeChange={onReplyFeedbackScopeChange}
          disabled={sendingMessage}
        />
      ) : null}
      {feedbackDraft && !replyFeedback && onCancelFeedback && onConvertRecallFeedbackToNormal ? (
        <ComposerRecallFeedbackBanner
          draft={feedbackDraft}
          onCancel={onCancelFeedback}
          onConvertToNormal={onConvertRecallFeedbackToNormal}
        />
      ) : null}
      {replyTarget && !feedbackMode ? (
        <ComposerReplyPreview
          target={replyTarget}
          onCancel={onCancelReply}
        />
      ) : null}
      {!feedbackMode ? (
        <ComposerDraftAttachments
          attachments={attachments}
          hasReplyTarget={Boolean(replyTarget)}
          onRemove={onRemoveAttachment}
        />
      ) : null}

      <div
        data-testid="chat-composer-input"
        className={`relative ${attachments.length > 0 ? 'px-4 pb-0 pt-2' : 'px-4 pb-0 pt-3'}`}
      >
        {askAnswerSlot}
        {pickerSlot}
        <ComposerCommandTextarea
          ref={textareaRef}
          value={inputValue}
          onChange={(event) => onInputChange(event.target.value)}
          onCompositionStart={onCompositionStart}
          onCompositionEnd={onCompositionEnd}
          placeholder={!sessionId
            ? t('chat.sessionRequired')
            : effectiveWaitingForReply
              ? t('chat.waitingForReply')
              : choiceOnlyAsk
                ? t('chat.askChoiceOnlyPlaceholder')
                : replyFeedback ? t('chat.replyFeedback.inputPlaceholder')
                  : feedbackMode ? t('chat.recallFeedback.inputPlaceholder')
                    : inputPlaceholder || t('chat.inputPlaceholder')}
          onKeyDown={onKeyDown}
          onPaste={feedbackMode || answeringAsk ? undefined : onPaste}
          disabled={inputDisabled}
          minHeight={48}
          className="max-h-64 resize-none border-0 bg-transparent p-0 text-[15px] leading-7 shadow-none placeholder:text-muted-foreground focus-visible:outline-hidden focus-visible:ring-0 focus-visible:ring-offset-0 disabled:cursor-not-allowed disabled:bg-transparent disabled:text-muted-foreground"
        />
      </div>
      {draftSaveWarning && !answeringAsk && !feedbackMode ? (
        <p role="status" className="px-4 pb-1.5 text-xs text-status-warning">
          {t(draftSaveWarning === 'clear_failed' ? 'offline.draftClearUnsaved'
            : draftSaveWarning === 'unavailable' ? 'offline.draftUnavailable' : 'offline.draftUnsaved')}
        </p>
      ) : null}
      <div
        data-testid="chat-composer-toolbar"
        className="flex items-end justify-between px-2.5 pb-2.5 pt-1"
      >
        <div data-testid="chat-composer-options" className="flex items-center gap-0.5">
          <div className="relative flex items-center gap-1">
            <ComposerAttachmentMenu
              isOpen={attachmentMenuOpen}
              coreModelSupportsVision={coreModelSupportsVision}
              onOpenChange={onAttachmentMenuOpenChange}
              onPickImage={onPickImage}
              onPickFile={onPickFile}
              recordAction={recordAction}
              disabled={!sessionId || feedbackMode || answeringAsk || attachmentsDisabled}
            />
            {recordSlot}
          </div>
          {voiceSlot}
          <span aria-hidden="true" className="mx-1 h-4 w-px bg-border/65" />
          {deliverySlot}
          <div className="relative">
            <SessionSafetyControl sessionId={sessionId} />
          </div>
          <ComposerReasoningControl
            value={reasoningPreference}
            efforts={reasoningOptions?.efforts}
            fixedEffort={fixedEffort}
            onChange={onReasoningPreferenceChange}
            disabled={!sessionId || feedbackMode || answeringAsk || effectiveWaitingForReply}
          />
        </div>
        <div data-testid="chat-composer-primary-action" className="flex items-center gap-2">
          <div data-testid="chat-composer-context-usage" className="shrink-0">
            {showContextUsage ? (
              <ContextUsageRing
                sessionId={sessionId}
                configuredWindowSize={coreModelContextWindow}
              />
            ) : null}
          </div>
          <button
            type="button"
            onClick={onPrimaryAction}
            disabled={
              !sessionId
              || sendingMessage
              || stoppingReply
              || (replyFeedback && !inputValue.trim())
              || (choiceOnlyAsk && !validChoiceSelected)
            }
            className={cn(
              'flex h-8 w-8 items-center justify-center rounded-lg transition-[background-color,box-shadow,color] duration-150 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background disabled:cursor-not-allowed disabled:bg-[hsl(var(--muted))] disabled:text-muted-foreground disabled:shadow-none',
              hasActionableContent
                ? 'bg-primary text-primary-foreground shadow-[0_4px_12px_hsl(var(--primary)/0.16)] hover:bg-[hsl(var(--primary)/0.92)]'
                : 'bg-[hsl(var(--secondary))] text-muted-foreground hover:bg-[hsl(var(--sidebar-hover))] hover:text-foreground',
            )}
            aria-label={actionLabel}
            title={actionLabel}
          >
            {sendingMessage || stoppingReply ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : effectiveWaitingForReply ? (
              <span aria-hidden="true" className="h-3 w-3 rounded-[2px] bg-current" />
            ) : (
              <ArrowUp className="h-4 w-4" />
            )}
          </button>
        </div>
      </div>
    </div>
  );
};
