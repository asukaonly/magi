import { useTranslation } from 'react-i18next';
import type { L1Event } from '@/api/modules/memory';
import { getMemorySourceLabel } from '@/utils/memory-source-copy';

export function formatExcerpt(raw: string, max = 140): string {
  const collapsed = raw.replace(/\s+/g, ' ').trim();
  if (collapsed.length <= max) {
    return collapsed;
  }
  return `${collapsed.slice(0, max - 1).trimEnd()}…`;
}

function formatTraceTime(timestamp: number, locale: string): string {
  if (!Number.isFinite(timestamp) || timestamp <= 0) {
    return '';
  }
  const ms = timestamp > 1e12 ? timestamp : timestamp * 1000;
  try {
    return new Intl.DateTimeFormat(locale || undefined, {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    }).format(new Date(ms));
  } catch {
    return '';
  }
}

export function FirstTraceText({ item }: { item: L1Event }) {
  const { t, i18n } = useTranslation('app');
  const timeLabel = formatTraceTime(item.timestamp, i18n.language);
  return (
    <div className="min-w-0 space-y-0.5">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        {item.source && <span className="rounded bg-background/80 px-1.5 py-0.5 font-medium text-foreground/80">
          {getMemorySourceLabel(t, item.source)}
        </span>}
        {timeLabel && <span>{timeLabel}</span>}
      </div>
      <p className="wrap-break-word text-xs leading-5 text-foreground">{formatExcerpt(item.content)}</p>
    </div>
  );
}
