import { describe, expect, it } from 'vitest';
import {
  applyStreamTextDelta,
  applyStreamTextReset,
  applyStreamStatusUpdate,
} from '@/stores/conversation-streaming';

describe('output limit recovery previews', () => {
  it('discards partial text while preserving published progress', () => {
    const turnId = 'turn';
    let messages = applyStreamTextDelta([], { turnId, textDelta: 'partial answer' }).messages;
    messages = applyStreamStatusUpdate(messages, {
      turnId, source: 'assistant', content: 'Checked the file',
    }).messages;

    const reset = applyStreamTextReset(messages, { turnId });

    expect(reset.messages[0].content).toBe('');
    expect(reset.messages[0].streaming).toBe(true);
    expect(reset.messages[0].runtimeStatuses).toEqual([
      expect.objectContaining({ content: 'Checked the file' }),
    ]);
    expect(messages[0].content).toBe('partial answer');
    expect(applyStreamTextReset(messages, { turnId: 'another' }).changed).toBe(false);
  });
});
