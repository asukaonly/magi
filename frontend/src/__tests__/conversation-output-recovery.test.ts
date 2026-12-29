import { describe, expect, it } from 'vitest';
import { applyChatPreview } from '@/domain/chat/preview';
import { previewChunk } from '@/test/preview';

describe('output limit recovery previews', () => {
  it('keeps an empty provider boundary pending until a real reply arrives', () => {
    const messages = applyChatPreview([], previewChunk('turn', 0, { kind: 'done' }));
    expect(messages).toMatchObject([{ content: '', streaming: true }]);
    const next = applyChatPreview(messages, previewChunk('turn', 1, { kind: 'text_delta', text: 'Answer' }));
    expect(next).toMatchObject([{ content: 'Answer', streaming: true }]);
  });

  it('discards partial text while preserving published progress', () => {
    const turnId = 'turn';
    const first = applyChatPreview([], previewChunk(turnId, 0, { kind: 'text_delta', text: 'partial answer' }));
    const messages = applyChatPreview(first, previewChunk(turnId, 1, {
      kind: 'status_update', text: 'Checked the file',
    }));
    const reset = applyChatPreview(messages, previewChunk(turnId, 2, { kind: 'text_reset' }));

    expect(reset[0].content).toBe('');
    expect(reset[0].streaming).toBe(true);
    expect(reset[0].runtimeStatuses).toEqual([
      expect.objectContaining({ content: 'Checked the file' }),
    ]);
    expect(messages[0].content).toBe('partial answer');
    const second = applyChatPreview(messages, previewChunk('another', 0, { kind: 'text_reset' }));
    expect(second.find(item => item.turnId === turnId)).toBe(messages[0]);
  });
});
