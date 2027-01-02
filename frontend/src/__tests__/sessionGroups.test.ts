import { describe, expect, it } from 'vitest';
import type { ChatSessionListItem } from '@/api';
import {
  classifySessionRecency,
  formatSessionTooltipTime,
  groupChatSessionsByRecency,
} from '@/domain/chat/session-groups';

const buildSession = (id: string, timestampSeconds: number): ChatSessionListItem => ({
  session_id: id,
  title: id,
  last_message_preview: '',
  last_timestamp: timestampSeconds,
  message_count: 1,
});

describe('session recency grouping', () => {
  const now = new Date(2027, 0, 10, 15, 30, 0).getTime();

  it('groups sessions into today, yesterday, last7Days, and older in order while omitting empty buckets', () => {
    const todayTs = Math.floor(new Date(2027, 0, 10, 9, 15, 0).getTime() / 1000);
    const yesterdayTs = Math.floor(new Date(2027, 0, 9, 21, 0, 0).getTime() / 1000);
    const threeDaysAgoTs = Math.floor(new Date(2027, 0, 7, 12, 0, 0).getTime() / 1000);
    const olderTs = Math.floor(new Date(2026, 11, 20, 8, 0, 0).getTime() / 1000);

    const groups = groupChatSessionsByRecency(
      [
        buildSession('unsaved', 0),
        buildSession('today', todayTs),
        buildSession('yesterday', yesterdayTs),
        buildSession('week', threeDaysAgoTs),
        buildSession('older', olderTs),
      ],
      now,
    );

    expect(groups.map((group) => [group.bucket, group.sessions.map((s) => s.session_id)])).toEqual([
      ['today', ['unsaved', 'today']],
      ['yesterday', ['yesterday']],
      ['last7Days', ['week']],
      ['older', ['older']],
    ]);
  });

  it('classifies midnight boundaries cleanly', () => {
    const startOfToday = new Date(2027, 0, 10, 0, 0, 0).getTime();
    const endOfYesterday = startOfToday - 1000;
    const sixDaysAgoStart = new Date(2027, 0, 4, 0, 0, 0).getTime();
    const sevenDaysAgoEnd = sixDaysAgoStart - 1000;

    expect(classifySessionRecency(startOfToday, now)).toBe('today');
    expect(classifySessionRecency(endOfYesterday, now)).toBe('yesterday');
    expect(classifySessionRecency(sixDaysAgoStart, now)).toBe('last7Days');
    expect(classifySessionRecency(sevenDaysAgoEnd, now)).toBe('older');
  });

  it('formats today tooltip as clock time and older tooltips with date and time', () => {
    const ts = new Date(2027, 0, 10, 9, 5, 0).getTime();
    expect(formatSessionTooltipTime(0, 'today', 'zh')).toBe('');
    expect(formatSessionTooltipTime(ts, 'today', 'zh')).toMatch(/09:05/);
    expect(formatSessionTooltipTime(ts, 'yesterday', 'en')).toContain('Jan');
  });
});
