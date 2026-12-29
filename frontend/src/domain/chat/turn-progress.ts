import { isTerminalRunState } from './run-state';
import type { ChatTimelineMessage } from './state';
import { insertTimelineMessageForTurn, isReply, isTurnPlaceholder } from './timeline';

/** Apply one scoped control read without replacing transcript content or draft streams. */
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
    isReply(item) || (isTerminalRunState(item.runState?.state) && state.run_id === item.runState?.run_id),
  )) return messages;

  const status = history.find(item => item.kind === 'status' && isTurnPlaceholder(item));
  const detail = status ?? history.find(item => item.kind === 'assistant');
  const next = messages.map(item => {
    if (item.turnId !== turnId) return item;
    if (item.role === 'user') return { ...item, runState: state };
    if (!isTurnPlaceholder(item) && !isReply(item) && item.messageKind !== 'assistant_interim') return item;
    const refreshText = status && item.kind === 'status' && !item.streaming;
    return {
      ...item, runState: state,
      content: refreshText ? status.content : item.content,
      traceSummary: detail?.traceSummary ?? item.traceSummary,
      traceAvailable: detail?.traceAvailable ?? item.traceAvailable,
    };
  });
  if (!status || status.traceDisplayMode === 'none' || current.some(item =>
    isReply(item) || isTurnPlaceholder(item) || item.messageKind === 'assistant_interim'
    || (item.role === 'user' && item.traceDisplayMode === 'none')
    || item.assistantSurfaceMode === 'none' || item.assistantSurfaceMode === 'reaction_only' || item.reaction,
  )) return next;
  return insertTimelineMessageForTurn(next, status);
}
