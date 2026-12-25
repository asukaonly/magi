import { useTranslation } from 'react-i18next';
import type { L1Event } from '@/api/modules/memory';
import { traceSpeaker, traceTime } from '@/domain/memory/tracePresentation';
import { getMemorySourceLabel } from '@/utils/memory-source-copy';

export function formatExcerpt(raw: string, max = 140): string {
  const collapsed = raw.replace(/\s+/g, ' ').trim();
  if (collapsed.length <= max) {
    return collapsed;
  }
  return `${collapsed.slice(0, max - 1).trimEnd()}…`;
}

type Trace = Pick<L1Event, 'event_type' | 'author_type' | 'timestamp' | 'source' | 'content' | 'metadata_json'>;

export function FirstTraceText({ item }: { item: Trace }) {
  const { t, i18n } = useTranslation('app');
  const timeLabel = traceTime(item, i18n.language, t, true);
  const speaker = traceSpeaker(item, t);
  return (
    <div className="min-w-0 space-y-0.5">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        {item.source && <span className="rounded bg-background/80 px-1.5 py-0.5 font-medium text-foreground/80">
          {getMemorySourceLabel(t, item.source)}
        </span>}
        {speaker && <span>{speaker}</span>}
        {timeLabel && <span>{timeLabel}</span>}
      </div>
      <p className="wrap-break-word text-xs leading-5 text-foreground">{formatExcerpt(item.content)}</p>
    </div>
  );
}
