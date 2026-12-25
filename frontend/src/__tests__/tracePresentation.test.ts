import { describe, expect, it } from 'vitest';
import { traceSpeaker, traceTime } from '@/domain/memory/tracePresentation';

const t = (key: string, options?: { date: string }) => [key, options?.date].filter(Boolean).join(' ');
const imported = (confidence: string, time = '2023-06-15T16:00:00Z') => ({
  source: 'history_import',
  event_type: 'history_import.document',
  timestamp: Date.parse(time) / 1000,
  metadata_json: {
    history_import: { timestamp_confidence: confidence },
    _temporal: { calendar_timezone_id: 'Asia/Shanghai' },
  },
});

describe('trace provenance', () => {
  it.each(['source_name', 'frontmatter'])('shows a calendar date in the source zone for %s', confidence => {
    const record = imported(confidence);
    expect(traceTime(record, 'en-US', t, true)).toBe('Jun 16, 2023');
    expect(traceTime(record, 'zh-CN', t)).toBe('2023年6月16日');
  });

  it('keeps explicit times and labels approximate file dates', () => {
    expect(traceTime(imported('frontmatter', '2023-06-16T02:18:00Z'), 'en-US', t)).toContain('10:18');
    expect(traceTime(imported('file_mtime'), 'en-US', t)).toMatch(/^memory.recall.modifiedTime .*2023/);
    expect(traceTime(imported('inferred'), 'en-US', t)).toMatch(/^memory.recall.approximateTime .*2023/);
  });

  it.each(['unknown', 'source_order'])('does not display synthetic ordering times for %s', confidence => {
    expect(traceTime(imported(confidence), 'en-US', t)).toBe('memory.recall.untimed');
  });

  it('distinguishes confirmed participants without inferring identity from the document or display name', () => {
    expect(traceSpeaker({ ...imported('source_name'), author_type: 'user' }, t)).toBe('');
    const chat = { event_type: 'history_import.chat' };
    expect(traceSpeaker({ ...chat, author_type: 'assistant' }, t)).toBe('memory.recall.speaker.assistant');
    expect(traceSpeaker({ ...chat, author_type: 'user' }, t)).toBe('memory.recall.speaker.you');
    expect(traceSpeaker({ ...chat, author_type: 'external' }, t)).toBe('memory.recall.speaker.other');
    expect(traceSpeaker(chat, t)).toBe('memory.recall.speaker.unknown');
  });
});
