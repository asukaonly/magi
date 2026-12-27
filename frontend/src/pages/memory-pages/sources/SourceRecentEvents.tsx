import { useContext, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { ExternalLink, Image, Trash2 } from 'lucide-react';
import type { L1Event } from '@/api/modules/memory';
import type { SourceStatusItem } from '@/api/modules/sources';
import { MemoryEvidenceButton, MemoryEvidenceDetail } from '@/components/memory/evidence/MemoryEvidenceButton';
import { PhotoViewer, photoPreviewClass } from '@/components/media/PhotoViewer';
import { TimelineMediaSuspended } from '@/components/media/timelineMediaAccess';
import { TimelineImage } from '@/components/media/TimelineImage';
import { SourceRecords, type SourceRecord } from '@/components/sources/records/SourceRecords';
import type { SourceFilters } from '@/components/sources/records/SourceRecordFilters';
import { Button } from '@/components/ui/button';
import { Switch } from '@/components/ui/switch';
import { InlineLoadError } from '@/components/ui/inline-load-error';
import { openExternalUrl } from '@/runtime/desktop';
import { formatOverviewTimestamp } from '../overview/overviewModel';
import type { SourceRecordAccounts } from './sourceRecordAccounts';
import { useSourcePreviews } from './useSourcePreviews';

export type { SourceDetailTimeRange } from '@/components/sources/records/SourceRecordFilters';

export function sourceEventPresentation(event: L1Event) {
  const media = event.presentation;
  return { ...media, title: media?.title || media?.location || event.content };
}

function SourcePreview({ event, asset, title, date, grid, fail }: {
  event: string; asset: string; title: string; date: string; grid: boolean; fail: (ref: string) => void;
}) {
  const { t } = useTranslation('app');
  const suspended = useContext(TimelineMediaSuspended);
  const label = t('memory.sourcesPage.detail.enlarge', { title, date });
  return <PhotoViewer title={title} meta={date} trigger={
    <Button variant="ghost" aria-label={label} disabled={suspended}
      className={'h-auto cursor-zoom-in overflow-hidden p-0 disabled:bg-muted disabled:opacity-100 ' + (grid ? 'aspect-4/3 w-full' : 'size-12 shrink-0')}>
      {suspended ? <Image aria-hidden className="size-4 text-muted-foreground" />
        : <TimelineImage asset={asset} size={256} className="size-full object-cover" fail={fail} />}
    </Button>
  } actions={<MemoryEvidenceButton target={{ title, eventIds: [event] }} label={t('timeline.find.original')} />}>
    {suspended ? <p role="status" className="grid h-44 place-items-center rounded-lg bg-muted text-sm text-muted-foreground">
      {t('memory.sourcesPage.detail.previewChecking')}
    </p> : <TimelineImage asset={asset} alt={title} className={photoPreviewClass} fail={fail} />}
  </PhotoViewer>;
}

interface Props extends SourceFilters {
  events: L1Event[];
  connections: SourceStatusItem[];
  accounts: SourceRecordAccounts;
  source: string;
  connection: string | null;
  verified: boolean;
  checking: boolean;
  loading: boolean;
  loadingMore: boolean;
  hasMore: boolean;
  partial: boolean;
  failed: boolean;
  retry: () => Promise<void>;
  onLoadMore: () => void;
  onRequestForgetEvent: (event: L1Event) => void;
}

export function SourcePreviewControls({ controls, name, verified, checking }: {
  controls: ReturnType<typeof useSourcePreviews>['controls'];
  name: (id: string) => string;
  verified: boolean;
  checking: boolean;
}) {
  const { t } = useTranslation('app');
  if (!controls.length) return null;
  return <div className="mt-4 space-y-2 border-t border-border/60 pt-3">
    <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
      {controls.map(({ id, enabled, saved, unavailable, toggle }) => {
        const label = t('memory.sourcesPage.detail.preview', { name: name(id) });
        return <div key={id} role="group" aria-label={label} className="flex flex-wrap items-center gap-2 text-sm">
          <Switch aria-label={label} checked={enabled} disabled={!enabled && (unavailable || !verified)} onCheckedChange={toggle} />
          <span className="min-w-0 wrap-anywhere">{label}</span>
          {(unavailable || !verified) && <span className="text-xs text-muted-foreground">
            {t(checking ? 'memory.sourcesPage.detail.previewChecking' : 'memory.sourcesPage.detail.previewPaused')}
          </span>}
          {saved && !enabled && <Button size="sm" variant="ghost" onClick={() => toggle(false)}>
            {t('memory.sourcesPage.detail.revoke')}
          </Button>}
        </div>;
      })}
    </div>
    <p className="text-xs leading-5 text-muted-foreground">{t('memory.sourcesPage.detail.previewHint')}</p>
  </div>;
}

export function SourceRecentEvents({
  events, connections, accounts, source, connection, verified, checking, loading, loadingMore, hasMore, onLoadMore, onRequestForgetEvent,
  partial, failed, retry, ...filters
}: Props) {
  const { t, i18n } = useTranslation('app');
  const [original, setOriginal] = useState<{ id: string; trigger: HTMLButtonElement }>();
  const previews = useSourcePreviews(source, connection, connections, events);
  const rows = events.map((event): SourceRecord => {
    const { title, image, kind, domain, artist, album, photo_count, visit_count, open_url } = sourceEventPresentation(event);
    const stamp = formatOverviewTimestamp(event.timestamp, i18n.language) || t('memory.sourcesPage.unknownTime');
    const date = new Date(event.timestamp * 1000);
    const account = event.metadata_json?.source_connection_id;
    const granted = (verified || checking) && image && image.event_id === event.event_id && image.source === source
      && image.connection_id === account && previews.allowed.has(image.connection_id);
    return {
      id: event.event_id, stamp, kind: kind ?? 'text', title,
      day: date.toLocaleDateString(i18n.language, { dateStyle: 'medium' }),
      time: date.toLocaleTimeString(i18n.language, { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }),
      details: [
        accounts.options.length > 1 || !connections.length || connection ? accounts.recordName(event) : null,
        domain, artist, album,
        visit_count ? t('memory.sourcesPage.detail.visitCount', { count: visit_count }) : null,
        photo_count && photo_count > 1 ? t('memory.sourcesPage.detail.photoCount', { count: photo_count }) : null,
      ],
      onOpen: trigger => setOriginal({ id: event.event_id, trigger }),
      picture: granted && !previews.failures.has(image.asset_ref)
        ? grid => <SourcePreview key={image.asset_ref} asset={image.asset_ref} event={event.event_id} date={stamp}
            title={title} grid={grid} fail={previews.fail} /> : undefined,
      actions: <>
        {verified && open_url && <Button variant="ghost" size="icon-sm"
          aria-label={t('memory.sourcesPage.detail.openWebpage', { domain })}
          onClick={() => { void openExternalUrl(open_url).catch(() => toast.error(t('memory.sourcesPage.detail.webFailed'))); }}>
          <ExternalLink className="size-4" />
        </Button>}
        <button type="button" disabled={!verified} onClick={() => onRequestForgetEvent(event)}
          aria-label={t('memory.sourcesPage.detail.forgetEventAria', { title })}
          className="inline-flex h-8 shrink-0 items-center gap-1 rounded-md px-2 text-xs text-[hsl(var(--memory-muted))] opacity-0 transition-opacity hover:bg-destructive/10 hover:text-destructive focus-visible:opacity-100 group-hover:opacity-100 pointer-coarse:opacity-100">
          <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
          <span>{t('memory.sourcesPage.detail.forgetEvent')}</span>
        </button>
      </>,
    };
  });
  const selected = original && rows.find(row => row.id === original.id);
  const status = failed
    ? <InlineLoadError message={t('memory.sourcesPage.error')} onRetry={() => { void retry(); }} />
    : partial && <p role="status" className="text-xs text-muted-foreground">{t('memory.sourcesPage.detail.partial')}</p>;
  return <TimelineMediaSuspended.Provider value={!verified}>
    <SourceRecords {...{ rows, loading, loadingMore, hasMore, onLoadMore, status }} filters={{ ...filters, queryLimit: 256 }}>
      <SourcePreviewControls controls={previews.controls} name={accounts.name} verified={verified} checking={checking} />
      {events.some(row => row.presentation?.image && previews.allowed.has(row.presentation.image.connection_id)
        && previews.failures.has(row.presentation.image.asset_ref)) &&
        <InlineLoadError message={t('memory.sourcesPage.detail.mediaUnavailable')} onRetry={previews.retry} />}
    </SourceRecords>
    {selected && original && <MemoryEvidenceDetail target={{ title: selected.title, eventIds: [selected.id] }}
      onClose={() => setOriginal(undefined)} restoreFocus={() => original.trigger.focus({ preventScroll: true })} />}
  </TimelineMediaSuspended.Provider>;
}
