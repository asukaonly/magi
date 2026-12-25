import { isRecord } from '@/utils/value-guards';

interface TraceMetadata {
  source?: unknown;
  event_type?: unknown;
  author_type?: unknown;
  timestamp?: unknown;
  metadata_json?: unknown;
}

type Translate = (key: string, options?: { date: string }) => string;

export function traceSpeaker(record: TraceMetadata, t: Translate) {
  if (record.event_type !== 'history_import.chat' && record.source !== 'chat') return '';
  switch (record.author_type) {
    case 'user': return t('memory.recall.speaker.you');
    case 'assistant': return t('memory.recall.speaker.assistant');
    case 'external': return t('memory.recall.speaker.other');
    default: return t('memory.recall.speaker.unknown');
  }
}

/** Preserve the source's calendar day and never show ordering anchors as event times. */
export function traceTime(record: TraceMetadata, locale: string, t: Translate, compact = false): string {
  const metadata = record.source === 'history_import' && isRecord(record.metadata_json)
    ? record.metadata_json : undefined;
  const history = isRecord(metadata?.history_import) ? metadata.history_import : undefined;
  const confidence = history?.timestamp_confidence;
  if (confidence === 'unknown' || confidence === 'source_order') return t('memory.recall.untimed');

  const timestamp = record.timestamp;
  if (typeof timestamp !== 'number' || !Number.isFinite(timestamp)) return '';
  const date = new Date(Math.abs(timestamp) > 1e12 ? timestamp : timestamp * 1000);
  if (!Number.isFinite(date.getTime())) return '';

  const temporal = isRecord(metadata?._temporal) ? metadata._temporal : undefined;
  const zone = typeof temporal?.calendar_timezone_id === 'string' ? temporal.calendar_timezone_id : undefined;
  const options: Intl.DateTimeFormatOptions = {
    year: !compact || history || date.getFullYear() !== new Date().getFullYear() ? 'numeric' : undefined,
    month: 'short', day: 'numeric',
  };
  if (confidence === 'source_name' || confidence === 'frontmatter') {
    // Date-only frontmatter and a literal midnight share the same stored precision.
    options.timeZone = zone;
    try {
      const clock = new Intl.DateTimeFormat('en-GB', {
        timeZone: zone, hourCycle: 'h23', hour: '2-digit', minute: '2-digit', second: '2-digit',
      }).format(date);
      if (confidence === 'source_name' || clock === '00:00:00') {
        return date.toLocaleDateString(locale, options);
      }
    } catch {
      return t('memory.recall.untimed');
    }
  }
  const dateText = date.toLocaleString(locale, { ...options, hour: '2-digit', minute: '2-digit' });
  if (confidence === 'file_mtime') return t('memory.recall.modifiedTime', { date: dateText });
  if (confidence === 'inferred') return t('memory.recall.approximateTime', { date: dateText });
  return dateText;
}
