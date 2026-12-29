import { isTerminalRunState } from './run-state';
import type { ChatTimelineMessage } from './state';
import { hasSettledSurface, insertTimelineMessageForTurn, isReply, isTurnPlaceholder, mergeTimelineMessage } from './timeline';

/** Refresh execution metadata without replacing committed text or a live preview. */
export function applyTurnProgress(
  messages: ChatTimelineMessage[],
  turnId: string,
  history: ChatTimelineMessage[],
): ChatTimelineMessage[] {
  const anchor = history.find(item => item.kind === 'user');
  const state = anchor?.runState;
  if (!anchor || !state || history.some(item => item.turnId !== turnId)) return messages;
  const current = messages.filter(item => item.turnId === turnId);
  if (!current.length) return messages;
  const terminal = isTerminalRunState(state.state);
  if (!terminal && current.some(item =>
    hasSettledSurface(item) || (isTerminalRunState(item.runState?.state) && state.run_id === item.runState?.run_id),
  )) return messages;

  const status = history.find(item => item.kind === 'status' && isTurnPlaceholder(item));
  const detail = status ?? history.find(item => item.kind === 'assistant');
  const retirePreview = terminal && (!status || status.traceDisplayMode === 'none');
  const visible = retirePreview
    ? messages.filter(item => item.turnId !== turnId || !isTurnPlaceholder(item))
    : messages;
  const next = visible.map(item => {
    if (item.turnId !== turnId) return item;
    if (item.role === 'user') return { ...item, runState: state };
    if (!isTurnPlaceholder(item) && !isReply(item) && item.messageKind !== 'assistant_interim') return item;
    if (status && isTurnPlaceholder(item)) return mergeTimelineMessage(item, status);
    return {
      ...item, runState: state,
      traceSummary: detail?.traceSummary ?? item.traceSummary,
      traceAvailable: detail?.traceAvailable ?? item.traceAvailable,
    };
  });
  if (!status || status.traceDisplayMode === 'none' || current.some(item =>
    hasSettledSurface(item) || isTurnPlaceholder(item) || item.messageKind === 'assistant_interim'
    || (item.role === 'user' && item.traceDisplayMode === 'none'),
  )) return next;
  return insertTimelineMessageForTurn(next, status);
}
