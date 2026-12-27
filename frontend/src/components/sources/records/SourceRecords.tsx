import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronRight, Globe, Grid2X2, List, Music2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { LoadingSpinner } from '@/components/ui/loading-spinner';
import { SourceRecordFilters, type SourceFilters } from './SourceRecordFilters';

export type RecordLayout = 'photos' | 'list';

/** Only host adapters supply actions and previews. Plugins never supply UI or image URLs. */
export interface SourceRecord {
  id: string;
  kind: 'photo' | 'music' | 'browser' | 'text';
  title: string;
  day: string;
  time: string;
  stamp: string;
  details?: (string | undefined | null)[];
  picture?: (grid: boolean) => ReactNode;
  onOpen?: (trigger: HTMLButtonElement) => void;
  actions?: ReactNode;
}

function RecordText({ row }: { row: SourceRecord }) {
  const details = row.details?.filter(Boolean);
  return <>
    <span className="line-clamp-2 text-sm font-medium leading-6 wrap-anywhere text-[hsl(var(--memory-title))]">{row.title}</span>
    {!!details?.length && <span className="mt-0.5 flex flex-wrap gap-x-3 text-xs leading-5 wrap-anywhere text-[hsl(var(--memory-muted))]">
      {details.map((item, i) => <span key={i}>{item}</span>)}
    </span>}
  </>;
}

function RecordItem({ row }: { row: SourceRecord }) {
  const Icon = row.kind === 'music' ? Music2 : row.kind === 'browser' ? Globe : undefined;
  return <article className="group flex min-w-0 items-center gap-3 py-3 md:px-1">
    <time className="hidden w-28 shrink-0 text-xs tabular-nums text-[hsl(var(--memory-muted))] md:block">{row.stamp}</time>
    {row.picture ? row.picture(false) : Icon &&
      <span className="grid size-10 shrink-0 place-items-center rounded-lg bg-[hsl(var(--memory-panel-subtle))] text-muted-foreground">
        <Icon aria-hidden className="size-4"/>
      </span>}
    <div className="min-w-0 flex-1">
      <time className="text-xs tabular-nums text-muted-foreground md:hidden">{row.stamp}</time>
      {row.onOpen
        ? <button type="button" data-reader-anchor={row.id} onClick={e => row.onOpen?.(e.currentTarget)}
            className="block w-full rounded-md text-left hover:underline focus-visible:ring-2 focus-visible:ring-ring">
            <RecordText row={row}/>
          </button>
        : <RecordText row={row}/>}
    </div>
    {row.actions}
  </article>;
}

function PhotoDays({ photos }: { photos: SourceRecord[] }) {
  const days = new Map<string, SourceRecord[]>();
  for (const photo of photos) {
    const group = days.get(photo.day) ?? [];
    group.push(photo);
    days.set(photo.day, group);
  }
  return <div className="space-y-6">
    {Array.from(days, ([day, records]) => <section key={day}>
      <h3 className="mb-2 text-sm font-medium">{day}</h3>
      <ul className="grid grid-cols-2 gap-3 sm:grid-cols-[repeat(auto-fill,minmax(148px,1fr))]">
        {records.map(row => <li key={row.id} className="min-w-0">
          {row.picture?.(true)}
          <div className="mt-1.5 flex items-baseline gap-2 text-xs text-[hsl(var(--memory-muted))]">
            <time className="tabular-nums">{row.time}</time>
            {row.onOpen
              ? <button type="button" data-reader-anchor={row.id} className="truncate rounded-sm hover:underline focus-visible:ring-2 focus-visible:ring-ring"
                  onClick={e => row.onOpen?.(e.currentTarget)}>{row.title}</button>
              : <span className="truncate">{row.title}</span>}
          </div>
          {!!row.details?.length && <p className="truncate text-xs text-muted-foreground">{row.details.filter(Boolean).join(' · ')}</p>}
        </li>)}
      </ul>
    </section>)}
  </div>;
}

interface SourceRecordsProps {
  rows: SourceRecord[];
  total?: number;
  loading: boolean;
  loadingMore: boolean;
  hasMore: boolean;
  filters: SourceFilters;
  onLoadMore: () => void;
  children?: ReactNode;
  status?: ReactNode;
  initialLayout?: RecordLayout;
  onLayoutChange?: (layout: RecordLayout) => void;
}

export function SourceRecords({
  rows, total, loading, loadingMore, hasMore, filters, onLoadMore, children, status, initialLayout, onLayoutChange,
}: SourceRecordsProps) {
  const { t } = useTranslation('app');
  const [layout, setLayout] = useState<RecordLayout>(initialLayout ?? 'list');
  const photos = rows.filter(row => row.kind === 'photo' && row.picture);
  const grid = layout === 'photos' && photos.length > 0;
  function switchLayout(next: RecordLayout) {
    setLayout(next);
    onLayoutChange?.(next);
  }
  return (
    <section className="min-w-0 rounded-2xl bg-[hsl(var(--memory-panel-elevated)/0.58)] px-4 py-5 shadow-[0_16px_42px_hsl(var(--memory-shadow)/0.035)] sm:px-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="space-y-1">
          <h2 className="text-lg font-semibold tracking-[-0.015em] text-[hsl(var(--memory-title))]">
            {t('memory.sourcesPage.detail.recentTitle')}
          </h2>
          {!loading && <p className="text-xs text-[hsl(var(--memory-muted))]" aria-live="polite">
            {total === undefined
              ? t('memory.sourcesPage.detail.recentCount', { count: rows.length })
              : t('memory.sourcesPage.detail.recentCountDetailed', {
                  total: total.toLocaleString(), shown: rows.length.toLocaleString(),
                })}
          </p>}
        </div>
        <SourceRecordFilters {...filters}/>
      </div>
      {children}
      {!loading && photos.length > 0 && <div className="mt-4 flex flex-wrap items-center gap-1">
        <Button size="sm" variant={grid ? 'ghost' : 'secondary'} aria-pressed={!grid} onClick={() => switchLayout('list')}>
          <List className="size-4"/>{t('memory.sourcesPage.detail.list')}
        </Button>
        <Button size="sm" variant={grid ? 'secondary' : 'ghost'} aria-pressed={grid} onClick={() => switchLayout('photos')}>
          <Grid2X2 className="size-4"/>{t('memory.sourcesPage.detail.gallery', { count: photos.length })}
        </Button>
      </div>}
      <div className="mt-4">
        {status}
        {loading ? <div className="flex items-center gap-2 py-4 text-sm text-muted-foreground">
          <LoadingSpinner className="size-4"/>{t('memory.sourcesPage.detail.eventsLoading')}
        </div> : grid ? <PhotoDays photos={photos}/> : rows.length > 0
          ? <div className="divide-y divide-[hsl(var(--memory-divider)/0.56)]">
              {rows.map(row => <RecordItem key={row.id} row={row}/>)}
            </div>
          : !status && !hasMore && <p className="py-5 text-center text-sm text-muted-foreground">
            {t('memory.sourcesPage.detail.eventsEmpty')}
          </p>}
      </div>
      {!loading && hasMore && <div className="mt-4 flex justify-center">
        <Button variant="outline" disabled={loadingMore} onClick={onLoadMore}>
          {loadingMore ? <LoadingSpinner className="size-4"/> : <ChevronRight className="size-4"/>}
          {t(loadingMore ? 'memory.sourcesPage.detail.loadingMore' : 'memory.sourcesPage.detail.loadMore')}
        </Button>
      </div>}
    </section>
  );
}
