import type { components } from '@/api/generated/product-events-types';
import type { ChatTimelineMessage, RuntimeStatusTrace } from './state';
import { closesPreview, insertTimelineMessageForTurn, isTurnPlaceholder } from './timeline';

export type ChatPreview = components['schemas']['ProductResponsePreview'];

function addStatus(
  previous: RuntimeStatusTrace[] = [],
  event: ChatPreview['event'],
): RuntimeStatusTrace[] {
  const content = event.text?.trim();
  if (!content) return previous;
  const stepLabel = event.step_label ?? null;
  const source = stepLabel === 'tool_call_narration' ? 'assistant_tool_call' : 'assistant';
  const last = previous[previous.length - 1];
  if (last?.source === source && last.stepLabel === stepLabel && last.content === content) return previous;
  return [...previous, { source, stepLabel, content }];
}

/** Only a reset can establish a new text prefix after an interrupted preview. */
export function applyChatPreview(messages: ChatTimelineMessage[], chunk: ChatPreview): ChatTimelineMessage[] {
  const { turn_id: turnId, persona_id: personaId, seq, event } = chunk;
  let slot = -1;
  let previous: ChatTimelineMessage['preview'];
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (message.turnId !== turnId) continue;
    if (closesPreview(message)) return messages;
    if (slot < 0 && isTurnPlaceholder(message)) slot = index;
    if (message.preview && (!previous || message.preview.seq > previous.seq)) previous = message.preview;
  }

  const next = previous ? previous.seq + 1 : 0;
  if (seq < next) return messages;
  const interrupted = event.kind !== 'text_reset' &&
    (seq !== next || Boolean(previous?.interrupted) || event.kind === 'error');
  const existing = messages[slot];
  const draft: ChatTimelineMessage = existing ? { ...existing } : {
    id: `stream_${turnId}`, role: 'assistant', kind: 'assistant', content: '',
    timestamp: Date.now(), turnId, streaming: true,
  };
  draft.personaId = personaId ?? draft.personaId ?? null;
  draft.preview = { seq, interrupted };

  if (interrupted || event.kind === 'text_reset') {
    if (draft.kind === 'assistant') draft.content = '';
    draft.streaming = true;
  } else if (event.kind === 'text_delta' && event.text) {
    draft.content = (draft.kind === 'assistant' ? draft.content : '') + event.text;
    draft.kind = 'assistant';
    draft.streaming = true;
  } else if (event.kind === 'status_update') {
    draft.runtimeStatuses = addStatus(draft.runtimeStatuses, event);
  } else if (event.kind === 'text_flush' || event.kind === 'done') {
    draft.content = draft.content.replace(/(?:\r?\n)+$/, '');
    // A tool decision can finish without producing display text.
    draft.streaming = !draft.content;
  }
  if (slot < 0) return insertTimelineMessageForTurn(messages, draft);
  const result = [...messages];
  result[slot] = draft;
  return result;
}
