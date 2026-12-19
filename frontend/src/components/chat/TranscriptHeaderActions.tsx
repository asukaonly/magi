import type { TranscriptTimelineInteractions } from './TimelineRowShared';
import type { ProjectedTraceEntryPresentation } from '@/domain/chat/presentation';
import type { ChatTimelineMessage, ChatTimelineReplyPreview } from '@/domain/chat/state';
import { QuickLabelAction } from './QuickLabelAction';
import { ReplyActionButton } from './ReplyActionButton';
import { TraceEntryButton } from './TraceEntryButton';
import { ReadMessageButton } from './TTSChatProvider';

type TranscriptHeaderActionsProps = {
  message: ChatTimelineMessage;
  replyPreview: ChatTimelineReplyPreview | null;
  canQuickLabel: boolean;
  showHeaderTraceEntry: boolean;
  traceEntry: ProjectedTraceEntryPresentation;
  traceEntryLabel: string;
  onSetReplyTarget: (reply: ChatTimelineReplyPreview | null) => void;
  onOpenTraceDrawer: (turnId: string) => void;
  onApplyLabelToMessage: TranscriptTimelineInteractions['onApplyLabelToMessage'];
};

export const TranscriptHeaderActions = ({
  message,
  replyPreview,
  canQuickLabel,
  showHeaderTraceEntry,
  traceEntry,
  traceEntryLabel,
  onSetReplyTarget,
  onOpenTraceDrawer,
  onApplyLabelToMessage,
}: TranscriptHeaderActionsProps) => {
  return (
    <>
      <ReadMessageButton message={message} />
      {replyPreview ? (
        <ReplyActionButton
          onClick={(event) => {
            event.preventDefault();
            event.stopPropagation();
            onSetReplyTarget(replyPreview);
          }}
        />
      ) : null}
      {canQuickLabel ? (
        <QuickLabelAction onApply={(label) => onApplyLabelToMessage(message, label)} />
      ) : null}
      {showHeaderTraceEntry ? (
        <TraceEntryButton
          traceEntry={traceEntry}
          label={traceEntryLabel}
          onOpenTraceDrawer={onOpenTraceDrawer}
        />
      ) : null}
    </>
  );
};
