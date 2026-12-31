import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { ProjectedExecutionProgressPresentation } from '@/domain/chat/presentation';
import type { ChatTimelineMessage } from '@/domain/chat/state';
import { isPendingRunState } from '@/domain/chat/run-state';
import { useLiveTurnProgress } from '@/hooks/useLiveTurnProgress';
import { useConversationStore } from '@/stores/conversation-store';
import type { TimelineExecutionBindings } from './TimelineRowShared';
import { AssistantRuntimePanel } from './AssistantRuntimePanel';
import { ExecutionProgressPanel, ExecutionRunActions } from './ExecutionProgressPanel';
import { TraceEntryButton } from './TraceEntryButton';

type TimelineExecutionPanelProps = {
  message: ChatTimelineMessage;
  executionProgress: ProjectedExecutionProgressPresentation | null;
  variant: 'card' | 'bubble';
  execution: TimelineExecutionBindings;
  shouldReduceMotion: boolean;
};

export const TimelineExecutionPanel = ({
  message, executionProgress, variant, execution, shouldReduceMotion,
}: TimelineExecutionPanelProps) => {
  const { t } = useTranslation('app');
  const [detailsExpanded, setDetailsExpanded] = useState(false);
  const storeSessionId = useConversationStore((state) => state.currentSessionId);
  const sessionId = execution.sessionId ?? storeSessionId;
  const turnId = executionProgress?.turnId ?? null;
  const isInterim = message.messageKind === 'assistant_interim';
  const active = Boolean(
    executionProgress
    && isPendingRunState(executionProgress.executionState)
    && (Boolean(message.streaming) || message.kind === 'status' || isInterim),
  );
  const needsAttention = Boolean(
    executionProgress
    && !['running', 'queued', 'completed'].includes(executionProgress.executionState),
  );

  useLiveTurnProgress({
    enabled: active && !needsAttention && detailsExpanded,
    sessionId,
    turnId,
    runId: message.runState?.run_id ?? null,
  });

  if (!executionProgress || !turnId) return null;

  const showProgress = active && (message.kind === 'status' || isInterim || !message.content.trim());
  const runtimeStatuses = isInterim && message.content.trim()
    ? [{ source: 'assistant_interim', content: message.content }, ...(message.runtimeStatuses ?? [])]
    : message.runtimeStatuses;
  const hasRuntime = Boolean(runtimeStatuses?.length);
  const hasDetails = hasRuntime || ((active || isInterim || variant === 'card') && Boolean(message.traceSummary || executionProgress.traceEntry.canOpen));
  const traceEntry = executionProgress.traceEntry.canOpen ? (
    <TraceEntryButton traceEntry={executionProgress.traceEntry} label={t('chat.trace.view')} onOpenTraceDrawer={execution.onOpenTraceDrawer} />
  ) : null;
  const actions = active ? (
    <ExecutionRunActions
      presentation={executionProgress}
      onCancel={() => void execution.onRequestRunCancel(turnId)}
      onDetach={() => void execution.onRequestRunDetach(turnId)}
    />
  ) : null;

  if (!active && !needsAttention && !hasDetails) return null;

  return (
    <div data-testid={`chat-execution-panel-${turnId}`}>
      {needsAttention && (
        <ExecutionProgressPanel
          variant="card"
          presentation={executionProgress}
          traceEntry={traceEntry}
          onCancel={() => void execution.onRequestRunCancel(turnId)}
          onDetach={() => void execution.onRequestRunDetach(turnId)}
        />
      )}
      <AssistantRuntimePanel
        runtimeStatuses={runtimeStatuses}
        streaming={active}
        showProgress={showProgress && !needsAttention}
        progressText={turnId === 'bootstrap-init-pending' ? message.content : undefined}
        shouldReduceMotion={shouldReduceMotion}
        actions={needsAttention ? undefined : actions}
        onExpandedChange={setDetailsExpanded}
      >
        {hasDetails && !needsAttention ? (
          <>
            <ExecutionProgressPanel variant="card" presentation={executionProgress} showActions={false} />
            {traceEntry}
          </>
        ) : null}
      </AssistantRuntimePanel>
    </div>
  );
};
