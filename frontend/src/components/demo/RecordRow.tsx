import { ChevronRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { SourceIcon } from '@/components/timeline/immersive/SourceIcon';
import type { DemoRecord, DemoSource } from '@/runtime/demo/contracts';
import { RecordPhoto } from './DemoPhoto';

export function RecordSourceIcon({ source, className }: { source: DemoSource; className?: string }) {
  const icon = source === 'browser' ? 'chrome_history' : source === 'note' ? 'manual_entry' : source;
  return <SourceIcon sourceType={icon} className={className} />;
}

export function useRecordDescription() {
  const { t } = useTranslation('demo');

  return (record: DemoRecord) => {
    const { at } = record;
    switch (record.source) {
      case 'chat': case 'note': return record.text;
      case 'music': return record.kind === 'local_recording' ? record.title : `${record.title} · ${record.artist}`;
      case 'git': return `${record.repo} · ${record.title}`;
      case 'browser': return `${record.title} · ${record.site}`;
      case 'photo': return record.place ?? t('record.noPlace');
      case 'calendar': return record.start === at ? record.title : t('record.scheduled', { title: record.title, start: record.start.slice(5, 16).replace('T', ' ') });
    }
  };
}

interface RecordRowProps {
  record: DemoRecord;
  onClick?: () => void;
  showDay?: boolean;
  compact?: boolean;
}

/** Recorded wall time is local to the scene, even when the reader is elsewhere. */
export function RecordRow({ record, onClick, showDay, compact }: RecordRowProps) {
  const { t } = useTranslation('demo');
  const { source, at } = record;
  const describe = useRecordDescription();
  const label = record.source === 'chat' ? t(record.role === 'user' ? 'you' : 'cast.assistant')
    : record.source === 'music' && record.kind === 'local_recording' ? t('record.recording')
    : t(`sources.${source}`);
  const body = <>
    <time dateTime={at} className="shrink-0 text-xs leading-6 tabular-nums text-muted-foreground">
      {showDay && at.slice(5, 10).replace('-', '/') + ' '}{at.slice(11, 16)}
    </time>
    <span className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-3">
      <span className="inline-flex shrink-0 items-center gap-1.5 text-xs leading-6 text-muted-foreground">
        <RecordSourceIcon source={source} className="size-3.5 self-center" />{label}
      </span>
      <span className="min-w-[min(12rem,100%)] flex-1 wrap-anywhere text-sm leading-6">{describe(record)}</span>
    </span>
    {onClick && <ChevronRight aria-hidden className="mt-1 size-4 shrink-0 text-muted-foreground" />}
  </>;
  const layout = 'flex w-full min-w-0 items-start gap-3 rounded-lg px-2 text-left ' + (compact ? 'py-1.5' : 'py-2');
  const row = onClick
    ? <button type="button" data-reader-anchor={record.id} className={layout + ' hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring'} onClick={onClick}>{body}</button>
    : <div className={layout}>{body}</div>;
  return source === 'photo'
    ? <div className="flex items-center">{row}<RecordPhoto record={record} /></div>
    : row;
}
