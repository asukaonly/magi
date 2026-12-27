import { useState } from 'react';
import { useInfiniteQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ArrowLeft, Search } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { PanelStatus } from '@/components/ui/panel-status';
import { MemoryPageSurface } from '@/components/memory/MemoryPageSurface';
import { SourceRecords, type RecordLayout, type SourceRecord } from '@/components/sources/records/SourceRecords';
import type { SourceDetailTimeRange } from '@/components/sources/records/SourceRecordFilters';
import type { DemoSource } from '@/runtime/demo/contracts';
import { hasRecordPhoto, RecordPhoto } from './DemoPhoto';
import { RecordSourceIcon, useRecordDescription } from './RecordRow';
import { ReaderStatus } from './ReaderControls';
import { useReadingPosition } from './useReadingPosition';
import type { ReaderProps } from './visit';

export interface SourceView {
  query: string;
  range: SourceDetailTimeRange;
  start?: string;
  end?: string;
  layout: RecordLayout;
}

interface Props extends ReaderProps {
  source: DemoSource;
  filters?: SourceView;
  onChange: (filters: SourceView) => void;
  onBack: () => void;
  onSearch: (query: string, source: DemoSource) => void;
}

export function DemoSourceDetail({
  state, client, source, position, openThread, goDay, onBack, onSearch, onChange,
  filters = { query: '', range: 'all', layout: source === 'photo' ? 'photos' : 'list' },
}: Props) {
  const { t } = useTranslation('demo');
  const describe = useRecordDescription();
  const { query, range, start, end, layout } = filters;
  const [draft, setDraft] = useState(query);
  const first = state.edition.begins;
  const last = state.edition.as_of.slice(0, 10);
  const count = state.edition.sources[source];
  const result = useInfiniteQuery({
    queryKey: ['demo', state.revision, 'source', source, query, start, end],
    initialPageParam: null as string | null,
    queryFn: ({ signal, pageParam }) => client.search({
      source, query, start, end, limit: source === 'photo' ? 100 : 50, cursor: pageParam,
    }, signal),
    getNextPageParam: page => page.next_cursor,
  });
  const viewport = useReadingPosition(position, !!result.data);
  const rows: SourceRecord[] = (result.data?.pages ?? []).flatMap(page => page.records).map(record => ({
    id: record.id,
    kind: record.source === 'photo' || record.source === 'music' || record.source === 'browser' ? record.source : 'text',
    title: describe(record),
    day: record.at.slice(0, 10), time: record.at.slice(11, 16), stamp: record.at.slice(5, 16).replace('T', ' '),
    picture: record.source === 'photo' && hasRecordPhoto(record.id)
      ? grid => <RecordPhoto record={record} grid={grid} /> : undefined,
    onOpen: () => record.source === 'chat' ? openThread(record.thread, record.id) : goDay(record.at.slice(0, 10), record.id),
  }));

  return <MemoryPageSurface viewportRef={viewport} subToolbar={<>
    <Button variant="ghost" size="sm" onClick={onBack}>
      <ArrowLeft className="size-4" />{t('app:memory.sourcesPage.actions.back')}
    </Button>
    <Button variant="ghost" size="sm" onClick={() => onSearch(draft.trim(), source)}>
      <Search className="size-4" />{t('search.title')}
    </Button>
  </>}>
    <header className="flex items-center gap-3 px-1 py-2">
      <RecordSourceIcon source={source} className="size-6" />
      <div>
        <h1 className="text-lg font-semibold">{t(`sources.${source}`)}</h1>
        <p className="text-xs leading-5 text-muted-foreground">
          {first} – {last} · {source === 'chat' ? t('origin.chatHistory') : t('origin.records', { count })}
        </p>
      </div>
    </header>
    <SourceRecords rows={rows} loading={result.isPending} loadingMore={result.isFetchingNextPage}
      hasMore={result.hasNextPage && !result.isFetchNextPageError} onLoadMore={() => { void result.fetchNextPage(); }}
      initialLayout={layout} onLayoutChange={next => onChange({ ...filters, layout: next })}
      status={result.isError ? <ReaderStatus query={result} /> : result.data?.pages.some(page => page.partial)
        ? <PanelStatus message={t('search.partial')} /> : null}
      filters={{
        timeRange: range, customStartDate: start ?? first, customEndDate: end ?? last,
        minDate: first, maxDate: last, queryDraft: draft, queryLimit: 128,
        onQueryDraftChange: setDraft, onSearch: () => onChange({ ...filters, query: draft.trim() }),
        onTimeRangeChange: next => {
          const days = next === 'last7Days' ? 7 : next === 'last30Days' ? 30 : 1;
          onChange({ ...filters, range: next, start: next === 'all' ? undefined : state.days.at(-days)?.date,
            end: next === 'all' ? undefined : last });
        },
        onApplyCustomRange: (from, to) => onChange({ ...filters, range: 'custom', start: from || first, end: to || last }),
      }} />
  </MemoryPageSurface>;
}
