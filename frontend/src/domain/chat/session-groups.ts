import type { ChatSessionListItem } from '@/api';
import { formatChatClockTime, normalizeChatTimestamp } from './timestamps';

export type SessionRecencyBucket = 'today' | 'yesterday' | 'last7Days' | 'older';

export interface ChatSessionGroup {
  bucket: SessionRecencyBucket;
  sessions: ChatSessionListItem[];
}

const BUCKET_ORDER: readonly SessionRecencyBucket[] = [
  'today',
  'yesterday',
  'last7Days',
  'older',
];

const MS_PER_DAY = 24 * 60 * 60 * 1000;

function startOfLocalDay(timestampMs: number): number {
  const date = new Date(timestampMs);
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
}

export function classifySessionRecency(
  timestamp: unknown,
  nowMs: number = Date.now(),
): SessionRecencyBucket {
  const normalized = normalizeChatTimestamp(timestamp, 0);
  if (!normalized) {
    return 'today';
  }
  const todayStart = startOfLocalDay(nowMs);
  if (normalized >= todayStart) {
    return 'today';
  }
  const yesterdayStart = todayStart - MS_PER_DAY;
  if (normalized >= yesterdayStart) {
    return 'yesterday';
  }
  const last7DaysStart = todayStart - 6 * MS_PER_DAY;
  if (normalized >= last7DaysStart) {
    return 'last7Days';
  }
  return 'older';
}

export function groupChatSessionsByRecency(
  sessions: readonly ChatSessionListItem[],
  nowMs: number = Date.now(),
): ChatSessionGroup[] {
  const grouped: Record<SessionRecencyBucket, ChatSessionListItem[]> = {
    today: [],
    yesterday: [],
    last7Days: [],
    older: [],
  };

  for (const session of sessions) {
    const bucket = classifySessionRecency(session.last_timestamp, nowMs);
    grouped[bucket].push(session);
  }

  return BUCKET_ORDER
    .filter((bucket) => grouped[bucket].length > 0)
    .map((bucket) => ({ bucket, sessions: grouped[bucket] }));
}

export function formatSessionTooltipTime(
  timestamp: unknown,
  bucket: SessionRecencyBucket,
  language: string,
): string {
  const normalized = normalizeChatTimestamp(timestamp, 0);
  if (!normalized) {
    return '';
  }
  if (bucket === 'today') {
    return formatChatClockTime(normalized, language);
  }
  const locale = language === 'en' ? 'en-US' : 'zh-CN';
  const date = new Date(normalized);
  const sameYear = date.getFullYear() === new Date().getFullYear();
  return new Intl.DateTimeFormat(locale, {
    ...(sameYear ? {} : { year: 'numeric' }),
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date);
}
