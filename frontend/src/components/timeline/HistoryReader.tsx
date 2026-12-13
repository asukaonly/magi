import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { historyApi, type HistoryEvent, type HistoryFilter, type HistoryQuery, type HistoryResults, type HistoryWindow } from '@/api/modules/timelineHistory';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { cn } from '@/lib/utils';
import { useSourceTypes } from './immersive/SourceIconProvider';
import { labelForSource, observationLabel, SourceIcon } from './immersive/SourceIcon';
import { experiencePath, type CalendarReturn } from './experiences/navigation';

/** The server uses an exclusive end time. Advance a calendar day across DST. */
export function localDateBounds(start: string, end: string) {
  const until = new Date(end + 'T00:00:00');
  until.setDate(until.getDate() + 1);
  return {
    start: start ? new Date(start + 'T00:00:00').getTime() / 1000 : undefined,
    end: end ? until.getTime() / 1000 : undefined,
  };
}

interface Props {
  onClose: () => void;
  initialAnchor?: string;
  range?: {start: number; end: number};
  sources?: string[];
  calendar?: CalendarReturn;
  onChoose?: (ids: string[]) => void;
  busy?: boolean;
}

export function HistoryReader({ onClose, initialAnchor, range, sources, calendar, onChoose, busy }: Props) {
  const { t, i18n } = useTranslation('app');
  const installedSources = useSourceTypes();
  const availableSources = new Set(['manual_entry', ...(sources ?? []), ...installedSources]);
  const begin = useRequestOwner();
  const [query, setQuery] = useState('');
  const [scope, setScope] = useState('all');
  const [source, setSource] = useState('');
  const [archived, setArchived] = useState(false);
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const filter = useRef<HistoryQuery | null>(null);
  const [results, setResults] = useState<HistoryResults | null>(null);
  const [nearby, setNearby] = useState<HistoryWindow | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const clear = () => {
    begin('read');
    filter.current = null;
    setSelected([]); setResults(null); setNearby(null); setLoading(false); setFailed(false);
  };
  useTimelineInvalidation(() => { clear(); setFailed(true); });
  const find = async (cursor?: string) => {
    if (!cursor) {
      clear();
      filter.current = {
        query: query.trim(), source_type: source || undefined, include_archived: archived,
        ...(scope === 'current' ? range : scope === 'dates' ? localDateBounds(startDate, endDate) : {}),
      };
    }
    if (!filter.current) return;
    const current = begin('read');
    setLoading(true);
    try {
      const page = await historyApi.find(filter.current, cursor);
      if (!current()) return;
      setResults(prev => prev && cursor ? {
        ...page,
        coverage: prev.coverage === 'partial' ? 'partial' : page.coverage,
        events: [...prev.events, ...page.events],
        experiences: [...new Map([...prev.experiences, ...page.experiences].map(item => [item.experience_id, item])).values()],
      } : page);
    } catch {
      if (current()) { clear(); setFailed(true); }
    } finally { if (current()) setLoading(false); }
  };
  const around = useCallback(async (key: string, direction?: 'before' | 'after', cursor?: string) => {
    const current = begin('read');
    const controls: HistoryFilter = {source_type: filter.current?.source_type, include_archived: filter.current?.include_archived};
    setLoading(true);
    setFailed(false);
    if (!direction) setNearby(null);
    try {
      const page = await historyApi.around(key, {
        ...controls, ...(direction === 'before' ? { before_cursor: cursor } : direction === 'after' ? { after_cursor: cursor } : {}),
      });
      if (!current()) return;
      setNearby(prev => {
        if (!prev || !direction) return page;
        const coverage = prev.coverage === 'partial' ? 'partial' : page.coverage;
        return direction === 'before'
          ? { ...prev, coverage, before_cursor: page.before_cursor, before: [...page.before, ...prev.before] }
          : { ...prev, coverage, after_cursor: page.after_cursor, after: [...prev.after, ...page.after] };
      });
    } catch {
      if (current()) {
        filter.current = null; setFailed(true); setNearby(null); setResults(null); setSelected([]);
      }
    } finally { if (current()) setLoading(false); }
  }, [begin]);
  useEffect(() => { if (initialAnchor) void around(initialAnchor); }, [around, initialAnchor]);
  const renderRecord = (record: HistoryEvent) => {
    const active = record.event_id === nearby?.anchor.event_id;
    const title = record.title || record.summary || labelForSource(record.source_type, t);
    return <article key={record.event_id} className={cn('flex gap-3 rounded-lg p-3 text-sm', active && 'bg-primary/5 ring-1 ring-inset ring-primary/20')}>
      {onChoose && !record.archived && <input type="checkbox" aria-label={title} className="mt-1 h-4 w-4 shrink-0 accent-primary"
        checked={selected.includes(record.event_id)} onChange={event => {
          const checked = event.target.checked;
          setSelected(list => checked ? [...list, record.event_id] : list.filter(key => key !== record.event_id));
        }}/>}
      <div className="min-w-0 grow space-y-1.5 wrap-anywhere">
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <SourceIcon sourceType={record.source_type}/><span>{observationLabel(record.source_type, record.timestamp, t)}</span>
          <time>{new Date(record.timestamp * 1000).toLocaleString(i18n.language)}</time>
          {record.archived && <span>{t('timeline.find.archived')}</span>}
          {!nearby && <span>{t(`timeline.find.match.${record.match}`)}</span>}
        </div>
        <h3 className="font-medium">{title}</h3>
        {record.content && record.content !== title && <p className="whitespace-pre-wrap text-foreground/80">{record.content}</p>}
        {record.correction_status !== 'uncorrected' && <p className="text-xs text-muted-foreground">
          {t(`timeline.find.${record.correction_status}`)} {record.correction_event_id &&
            <button className="underline" onClick={() => void around(record.correction_event_id!)}>{t('timeline.find.correction')}</button>}
        </p>}
        {!active && <button type="button" className="text-xs text-primary underline-offset-4 hover:underline"
          onClick={() => void around(record.event_id)}>{t('timeline.find.around')}</button>}
      </div>
    </article>;
  };
  return <Dialog open onOpenChange={open => { if (!open) onClose(); }}>
    <DialogContent className="flex max-h-[90vh] max-w-3xl flex-col overflow-hidden max-sm:h-full max-sm:max-h-none max-sm:rounded-none">
      <DialogHeader>
        <DialogTitle>{t(nearby || initialAnchor ? 'timeline.find.around' : 'timeline.find.title')}</DialogTitle>
        <DialogDescription>{t(nearby || initialAnchor ? 'timeline.find.nearHint' : 'timeline.find.hint')}</DialogDescription>
      </DialogHeader>
      {!nearby && !initialAnchor && <form className="flex flex-wrap items-center gap-2 px-6 pb-3 text-sm"
        onSubmit={event => {event.preventDefault(); void find();}}>
        <Input type="search" maxLength={256} autoFocus aria-label={t('timeline.find.query')} placeholder={t('timeline.find.query')} value={query}
          onChange={e => {clear(); setQuery(e.target.value);}} className="min-w-36 flex-1"/>
        <Button type="submit" disabled={loading}>{t('timeline.find.search')}</Button>
        <div className="flex w-full flex-wrap items-center gap-3">
          <select aria-label={t('timeline.find.scope')} value={scope} onChange={e => {clear(); setScope(e.target.value);}} className="rounded-md border bg-background p-2">
            <option value="all">{t('timeline.find.all')}</option>
            {range && <option value="current">{t('timeline.find.current')}</option>}
            <option value="dates">{t('timeline.find.dates')}</option>
          </select>
          {scope === 'dates' && <>
            <input type="date" aria-label={t('timeline.find.from')} max={endDate} value={startDate} onChange={e => {clear(); setStartDate(e.target.value);}}/>
            <input type="date" aria-label={t('timeline.find.until')} min={startDate} value={endDate} onChange={e => {clear(); setEndDate(e.target.value);}}/>
          </>}
          <select aria-label={t('timeline.find.source')} value={source} className="max-w-48 rounded-md border bg-background p-2"
            onChange={e => {clear(); setSource(e.target.value);}}>
            <option value="">{t('timeline.find.sources')}</option>
            {[...availableSources].map(value => <option value={value} key={value}>{labelForSource(value, t)}</option>)}
          </select>
          <label className="flex items-center gap-2"><input type="checkbox" checked={archived} onChange={e => {clear(); setArchived(e.target.checked);}}/>{t('timeline.find.includeArchive')}</label>
        </div>
      </form>}
      <div className="min-h-0 flex-1 space-y-2 overflow-y-auto px-4 pb-4">
        {loading && <p role="status" className="p-3 text-sm text-muted-foreground">{t('common.loading')}</p>}
        {failed && <p role="alert" className="p-3 text-sm">{t('timeline.find.failed')}</p>}
        {(nearby ?? results)?.coverage === 'partial' && <p role="status" className="p-3 text-sm">{t('timeline.find.partial')}</p>}
        {nearby ? <>
          {results && <Button size="sm" variant="ghost" onClick={() => {begin('read'); setLoading(false); setNearby(null);}}>{t('timeline.find.results')}</Button>}
          {filter.current?.source_type && <Button variant="ghost" size="sm" onClick={() => {
            if (filter.current) filter.current = {...filter.current, source_type: undefined};
            setSource(''); setResults(null); void around(nearby.anchor.event_id);
          }}>{t('timeline.find.clearSource')}</Button>}
          {nearby.before_cursor && <Button variant="ghost" disabled={loading} onClick={() => void around(nearby.anchor.event_id, 'before', nearby.before_cursor ?? undefined)}>{t('timeline.find.before')}</Button>}
          {nearby.before.map(renderRecord)}
          {renderRecord(nearby.anchor)}
          {nearby.after.map(renderRecord)}
          {nearby.after_cursor && <Button variant="ghost" disabled={loading} onClick={() => void around(nearby.anchor.event_id, 'after', nearby.after_cursor ?? undefined)}>{t('timeline.find.after')}</Button>}
        </> : results && <>
          {results.experiences.map(item => <Link className="block p-3 text-sm text-primary" key={item.experience_id}
            to={experiencePath(item.experience_id)} state={{calendar}}>{t('timeline.find.openExperience')} · {item.title}</Link>)}
          {results.events.map(renderRecord)}
          {!results.events.length && !results.experiences.length && results.coverage === 'complete' && <p className="p-3 text-sm">{t('timeline.find.empty')}</p>}
          {results.next_cursor && <Button variant="outline" disabled={loading} onClick={() => void find(results.next_cursor ?? undefined)}>{t('timeline.find.more')}</Button>}
        </>}
      </div>
      {onChoose && selected.length > 0 && <div className="flex justify-end border-t p-4">
        <Button disabled={busy} onClick={() => onChoose(selected)}>{t('timeline.find.choose', {count: selected.length})}</Button>
      </div>}
    </DialogContent>
  </Dialog>;
}
