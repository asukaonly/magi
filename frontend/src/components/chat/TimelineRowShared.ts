import type { PointMenuAnchor } from '@/components/ui/point-menu';
import type { ChatTimelineMessage, ChatTimelineReplyPreview } from '@/domain/chat/state';
import type { RecallFeedbackDraftInput } from '@/domain/chat/recall-feedback';

export type TimelineAssistantPersona = {
  name: string;
  avatar: string;
};

export type TimelineAssistantIdentity = {
  name: string;
  avatar: string;
  personas?: Record<string, TimelineAssistantPersona>;
};

export type TimelineExecutionBindings = {
  sessionId?: string | null;
  onOpenTraceDrawer: (turnId: string) => void;
  onRequestRunCancel: (turnId: string) => void;
  onRequestRunDetach: (turnId: string) => void;
};

export type TimelineRowSharedProps = {
  assistant: TimelineAssistantIdentity;
  shouldReduceMotion: boolean;
  execution: TimelineExecutionBindings;
};

export type TranscriptTimelineInteractions = {
  currentSessionId: string | null;
  onSetReplyTarget: (reply: ChatTimelineReplyPreview | null) => void;
  onOpenImagePreview: (payload: { name: string; url: string }) => void;
  onOpenMessageContextMenu: (message: ChatTimelineMessage, anchor: PointMenuAnchor) => void;
  onApplyLabelToMessage: (message: ChatTimelineMessage, nextLabel: { kind: 'text' | 'emoji'; text: string }) => Promise<boolean>;
  recallFeedbackDisabled?: boolean;
  onStartRecallFeedback?: (draft: RecallFeedbackDraftInput) => void;
};
