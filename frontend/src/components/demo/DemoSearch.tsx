import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useOriginalPages } from './readerQueries';
import { Search } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { ChoiceField } from '@/components/ui/select';
import { PanelStatus } from '@/components/ui/panel-status';
import type { DemoSource } from '@/runtime/demo/contracts';
import { MemoryPageSurface } from '@/components/memory/MemoryPageSurface';
import { demoSources } from './demoSources';
import { DemoDisclosure } from './DemoDisclosure';
import { RecordRow } from './RecordRow';
import { ReaderLink, ReaderStatus, TRAIN_TRACK } from './ReaderControls';
import { useReadingPosition } from './useReadingPosition';
import type { ReaderProps } from './visit';

function KeywordSuggestions({ source, onChoose }: { source?: DemoSource; onChoose: (keyword: string) => void }) {
  const { t } = useTranslation('demoReader');
  const examples: DemoSource[] = source ? [source] : ['chat', 'music', 'browser'];
  return (
    <div className="space-y-3 py-8">
      <PanelStatus message={t('tryKeyword')} className="py-0" />
      <div className="flex flex-wrap justify-center gap-2">
        {examples.map(kind => {
          const keyword = t(`keywords.${kind}`);
          return (
            <Button key={kind} variant="outline" size="sm" onClick={() => onChoose(keyword)}>
              {keyword}
            </Button>
          );
        })}
        <Button variant="ghost" size="sm" onClick={() => onChoose('')}>{t('clearKeyword')}</Button>
      </div>
    </div>
  );
}

export type SearchDates = { start: string; end: string };

export function DemoSearch({ state, client, query, source, dates, search, position, goDay, openThread, continueFriday, goFriday }: ReaderProps & {
  query: string; source?: DemoSource; dates?: SearchDates;
  search: (query: string, source?: DemoSource, dates?: SearchDates) => void;
}) {
  const { t } = useTranslation('demo');
  const [draft, setDraft] = useState(query);
  function find(word: string, filter?: DemoSource) {
    search(word, filter, dates);
  }
  const results = useOriginalPages(client, { query, source, ...dates, limit: 25 });
  const rows = results.data?.pages.flatMap(page => page.records);
  const viewport = useReadingPosition(position, !!rows);
  const partial = results.data?.pages.some(page => page.partial);
  const trainSong = continueFriday && rows?.some(row =>
    row.id === TRAIN_TRACK && row.source === 'music' && row.title === query,
  );
  return <MemoryPageSurface scrollable={false}>
    <h1 className="text-lg font-semibold">{t('search.title')}</h1>
    <form className="flex flex-wrap gap-2" onSubmit={event => { event.preventDefault(); find(draft.trim(), source); }}>
      <Input value={draft} maxLength={128} onChange={event => setDraft(event.target.value)}
        aria-label={t('search.title')} placeholder={t('search.placeholder')} className="min-w-32 flex-1" />
      <ChoiceField<DemoSource | ''> value={source ?? ''} onChange={value => find(draft.trim(), value || undefined)}
        ariaLabel={t('search.source')} className="w-40"
        options={[{ label: t('search.all'), value: '' }, ...demoSources.map(value => ({ value, label: t(`sources.${value}`) }))]} />
      <Button type="submit"><Search className="size-4" />{t('search.submit')}</Button>
    </form>
    {dates ? <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
      <span>{dates.start} – {dates.end}</span>
      <Button variant="ghost" size="sm" onClick={() => search(draft.trim(), source)}>{t('search.allDates')}</Button>
    </div> : <p className="text-xs leading-5 text-muted-foreground">{t('search.hint')}</p>}
    <div ref={viewport} key={JSON.stringify([query, source, dates])} className="min-h-0 flex-1 overflow-y-auto pb-6">
      {source === 'chat' && !query && !dates && (
        <div className="mb-3 border-b border-border/60 pb-3">
          <DemoDisclosure name="threads" label={t('memory.threads')} position={position}>
            <ul className="mt-2 grid gap-x-4 sm:grid-cols-2">
              {Object.entries(state.edition.threads).map(([id, title]) => (
                <li key={id}>
                  <ReaderLink label={title} anchor={`thread-${id}`} onClick={() => openThread(id)} />
                </li>
              ))}
            </ul>
          </DemoDisclosure>
        </div>
      )}
      {!rows ? <ReaderStatus query={results} /> : <>
        {partial && <PanelStatus message={t('search.partial')} />}
        {!rows.length && !partial && !results.hasNextPage && (query
          ? <KeywordSuggestions source={source} onChoose={word => { setDraft(word); find(word, source); }} />
          : <PanelStatus message={t('search.empty')} />)}
        <ul className="divide-y divide-border/60">
          {rows.map(record => <li key={record.id} className="py-1">
            <RecordRow record={record} showDay onClick={() => {
              if (record.source === 'chat') openThread(record.thread, record.id);
              else goDay(record.at.slice(0, 10), record.id);
            }} />
          </li>)}
        </ul>
        {trainSong && <ReaderLink label={t('demoReader:friday')} onClick={goFriday} />}
        {results.hasNextPage && <Button variant="outline" className="mt-3" busy={results.isFetchingNextPage}
          onClick={() => { void results.fetchNextPage(); }}>{t(results.isFetchNextPageError ? 'retry' : 'search.more')}</Button>}
      </>}
    </div>
  </MemoryPageSurface>;
}
