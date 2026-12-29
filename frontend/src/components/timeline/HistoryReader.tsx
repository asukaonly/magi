import { Checkbox } from '@/components/ui/checkbox';
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { X } from 'lucide-react';
import { Link } from 'react-router';
import { historyApi, type DiscoveryReasons, type HistoryEvent, type HistoryFilter, type HistoryQuery, type HistoryWindow } from '@/api/modules/timelineHistory';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { ChoiceField } from '@/components/ui/select';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { HistoryDateRange } from './HistoryDateRange';
import { ReflectionAction } from './album/Reflections';
import { SealAction, SealSelected } from './album/SealedRecords';
import { TimelinePrivacyButton } from './TimelinePrivacy';
import { searchClues } from './searchClues';
import { DiscoveryCoverage, DiscoveryRecords, useHistoryDiscovery } from './HistoryDiscovery';
import { useHistoryTarget } from './useHistoryTarget';
import { RecordCaption } from './RecordCaption';
import { cn } from '@/lib/utils';
import { useSourceTypes } from './immersive/SourceIconProvider';
import { labelForSource, observationLabel, SourceIcon } from './immersive/SourceIcon';
import { experiencePath, type CalendarReturn } from './experiences/navigation';
import { useReaderLifetime } from './experiences/suggestionRefresh';

/** The server uses an exclusive end time. Advance a calendar day across DST. */
export function localDateBounds(start: string, end: string) {
  const until = new Date(end + 'T00:00:00');
  until.setDate(until.getDate() + 1);
  return {
    start: start ? new Date(start + 'T00:00:00').getTime() / 1000 : undefined,
    end: end ? until.getTime() / 1000 : undefined,
  };
}

export type HistorySearch = Pick<HistoryQuery, 'query' | 'start' | 'end'>;

function dateInput(at?: number) {
  if (at === undefined) return '';
  const local = new Date(at * 1000);
  return new Date(local.getTime() - local.getTimezoneOffset() * 60000).toISOString().slice(0,10);
}

interface Props {
  initialSearch?: HistorySearch;
  initialSelecting?: boolean;
  onClose: () => void;
  initialAnchor?: string;
  range?: {start: number; end: number};
  sources?: string[];
  calendar?: CalendarReturn;
  onChoose?: (ids: string[]) => void;
  busy?: boolean;
  disabledEventIds?: string[];
  excludedEventIds?: string[];
}

const isConversation = (row: HistoryEvent) => ['chat', 'conversation', 'chat_message', 'chat_projector'].includes(row.source_type);

export function HistoryReader({ onClose, initialSearch, initialSelecting, initialAnchor, range, sources, calendar, onChoose, busy, disabledEventIds, excludedEventIds }: Props) {
  useReaderLifetime();
  const { t, i18n } = useTranslation('app');
  const installedSources = useSourceTypes();
  const [foundSources, setFoundSources] = useState<string[]>([]);
  const primary = useHistoryTarget();
  const secondary = useHistoryTarget();
  const {read: readFirst, reset: resetFirst} = primary;
  const {read: readSecond, reset: resetSecond} = secondary;
  const [secondQuery, setSecondQuery] = useState<string>();
  const [secondActive, setSecondActive] = useState(false);
  const [targets, setTargets] = useState<HistoryQuery[]>([]);
  const active = secondActive ? secondary : primary;
  const {results, discovery, discover, refresh: refreshSearch} = active;
  const {state: related, run: relate, reset: clearRelated} = useHistoryDiscovery();
  const [preferDiscovery, setShowDiscovery] = useState(false);
  const members = new Set(disabledEventIds);
  const excluded = new Set(excludedEventIds);
  const [chronological, setChronological] = useState(false);
  const widenNearby = useRef(false);
  const begin = useRequestOwner();
  const [initial] = useState(initialSearch);
  const [query, setQuery] = useState(initial?.query ?? '');
  const [scope, setScope] = useState(initial?.start !== undefined || initial?.end !== undefined ? 'dates' : 'all');
  const [source, setSource] = useState('');
  const [startDate, setStartDate] = useState(() => dateInput(initial?.start));
  const [endDate, setEndDate] = useState(() => dateInput(initial?.end === undefined ? undefined : initial.end - 1));
  const filter = useRef<HistoryQuery | null>(null);
  const [nearby, setNearby] = useState<HistoryWindow | null>(null);
  const [selecting, setSelecting] = useState(Boolean(initialSelecting));
  const [selected, setSelected] = useState<Pick<HistoryEvent, 'event_id' | 'title' | 'timestamp'>[]>([]);
  const eligible = selected.filter(item => !members.has(item.event_id) && !excluded.has(item.event_id));
  const [expanded, setExpanded] = useState(false);
  const remove = (id: string) => setSelected(rows => rows.filter(item => item.event_id !== id));
  const activeRow = useRef<HTMLElement>(null);
  const relatedAction = useRef<HTMLButtonElement>(null);
  const expandedRow = useRef<string>();
  const pendingScroll = useRef(0);
  const scrollArea = useRef<HTMLDivElement>(null);
  const savedScroll = useRef(0);
  const dateLabel = (at: number) => new Date(at * 1000).toLocaleString(i18n.language, {dateStyle:'medium', timeStyle:'short'});
  const activeId = nearby?.anchor.event_id;
  const showingRelated = Boolean(related);
  const awaitingRelated = related?.page === 'loading';
  const showContext = typeof related?.page !== 'object';
  useEffect(() => {
    const row = activeRow.current;
    const area = scrollArea.current;
    const wasExpanded = expandedRow.current === activeId;
    expandedRow.current = showingRelated ? activeId : undefined;
    if (activeId && row && area) {
      const action = relatedAction.current;
      const long = row.offsetHeight > area.clientHeight * 0.7;
      const target = long && action && (showingRelated || wasExpanded) ? action : row;
      // A short loading notice can constrain scrolling until the results
      // arrive. Respect changes of focus or scroll while the user waits.
      if (showingRelated && wasExpanded && !awaitingRelated) {
        if (target === action && document.activeElement === action && area.scrollTop === pendingScroll.current) {
          action.scrollIntoView?.({block:'start'});
        }
        return;
      }
      target.scrollIntoView?.({block:showingRelated ? 'start' : 'center'});
      target.focus({preventScroll:true});
      pendingScroll.current = area.scrollTop;
    } else if (scrollArea.current) {
      scrollArea.current.scrollTop = savedScroll.current;
    }
  }, [activeId, showingRelated, awaitingRelated]);
  const [readingWindow, setLoading] = useState(false);
  const loading = readingWindow || active.pending;
  const [failed, setFailed] = useState(false);
  const clear = useCallback(() => {
    begin('read');
    resetFirst(); resetSecond(); clearRelated(); setShowDiscovery(false);
    setTargets([]); setSecondActive(false);
    widenNearby.current = false;
    filter.current = null;
    savedScroll.current = 0; setNearby(null); setLoading(false); setFailed(false);
  }, [begin, resetFirst, resetSecond, clearRelated]);
  const invalidate = useCallback(() => {
    clear(); setFoundSources([]); setSource(''); setSelected([]); setSelecting(false); setExpanded(false); setFailed(true);
  }, [clear]);
  useTimelineInvalidation(invalidate);
  const rememberSources = useCallback((values: string[]) => {
    setFoundSources(prev => [...new Set([...prev, ...values])]);
  }, []);
  const search = useCallback((request: HistoryQuery, other?: string) => {
    clear();
    filter.current = request;
    const second = other ? {...request, query:other} : undefined;
    setTargets(second ? [request, second] : [request]);
    void readFirst(request, invalidate, rememberSources);
    if (second) void readSecond(second, invalidate, rememberSources);
  }, [clear, invalidate, readFirst, readSecond, rememberSources]);
  useEffect(() => {
    if (initial) search({...initial, include_archived:true});
  }, [initial, search]);
  const invalidPair = secondQuery !== undefined &&
    (!query.trim() || !secondQuery.trim() || query.trim() === secondQuery.trim());
  const find = (text = query) => search({
    query: text.trim(), source_type: source || undefined, include_archived: true,
    ...(scope === 'current' ? range : scope === 'dates' ? localDateBounds(startDate, endDate) : {}),
  }, secondQuery?.trim());
  const switchTarget = (target: HistoryQuery, second: boolean) => {
    filter.current = target;
    setSecondActive(second);
    setShowDiscovery(false);
    savedScroll.current = 0;
    scrollArea.current?.scrollTo?.(0, 0);
  };
  const around = useCallback(async (key: string, direction?: 'before' | 'after', cursor?: string) => {
    const current = begin('read');
    if (!direction) clearRelated();
    const controls: HistoryFilter = {source_type: widenNearby.current ? undefined : filter.current?.source_type, include_archived: true};
    setLoading(true);
    setFailed(false);
    if (!direction && !activeRow.current) savedScroll.current = scrollArea.current?.scrollTop ?? 0;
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
      if (current()) invalidate();
    } finally { if (current()) setLoading(false); }
  }, [begin, clearRelated, invalidate]);
  useEffect(() => {
    if (initialAnchor) {
      setSelected([]); setExpanded(false); setSelecting(false); setNearby(null);
      void around(initialAnchor);
    }
  }, [around, initialAnchor]);
  const renderRecord = (record: HistoryEvent, reasons?: DiscoveryReasons, action?: ReactNode) => {
    const active = record.event_id === nearby?.anchor.event_id;
    const title = record.title || record.summary || labelForSource(record.source_type, t);
    const inExperience = members.has(record.event_id);
    const removed = excluded.has(record.event_id);
    const checked = eligible.some(row => row.event_id === record.event_id);
    return <article key={record.event_id} ref={active ? activeRow : undefined} tabIndex={active ? -1 : undefined}
      className={cn('flex gap-3 rounded-lg p-3 text-sm outline-none', active && 'bg-primary/5 ring-1 ring-inset ring-primary/20')}>
      {selecting && onChoose && !record.archived && <Checkbox aria-label={title}
        className="mt-1" disabled={busy || inExperience || removed || (!checked && eligible.length >= 5000)}
        checked={checked} onChange={event => {
          if (!event.target.checked) remove(record.event_id);
          else setSelected(rows => [...rows, {event_id:record.event_id, title, timestamp:record.timestamp}]);
        }}/>}
      <div className="min-w-0 grow space-y-1.5 wrap-anywhere">
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <SourceIcon sourceType={record.source_type}/><span>{observationLabel(record.source_type, record.timestamp, t)}</span>
          {record.speaker && <span className="font-medium">
            {t(`timeline.find.speaker.${record.speaker.role}`)}
            {record.speaker.name && <> · <bdi>{record.speaker.name}</bdi></>}
          </span>}
          <time>{dateLabel(record.timestamp)}</time>
          {inExperience && <span>{t('timeline.find.alreadyIn')}</span>}
          {removed && <span>{t('timeline.find.excluded')}</span>}
          {active && <span className="font-medium text-primary">{t('timeline.find.focus')}</span>}
          {record.archived && <span>{t('timeline.find.archived')}</span>}
          {reasons ? <span className="text-primary">{reasons.map(reason => t(`timeline.find.reason.${reason}`)).join(' · ')}</span> :
            !nearby && <span>{t(`timeline.find.match.${record.match}`)}</span>}
        </div>
        {isConversation(record) && record.content.startsWith(title) ?
          <p className="whitespace-pre-wrap">{record.content.replace(/\*\*([^*\n]+)\*\*/g, '$1')}</p> :
          <>
            <h3 className="font-medium"><RecordCaption title={title} compact={record.compact_title}/></h3>
            {record.content && record.content !== title && record.content !== record.compact_title &&
              <p className="whitespace-pre-wrap text-foreground/80">{record.content}</p>}
          </>}
        {record.correction_status !== 'uncorrected' && <p className="text-xs text-muted-foreground">
          {t(`timeline.find.${record.correction_status}`)} {record.correction_event_id &&
            <button className="underline" onClick={() => void around(record.correction_event_id!)}>{t('timeline.find.correction')}</button>}
        </p>}
        {!active && <button type="button" className="text-xs text-primary underline-offset-4 hover:underline"
          onClick={() => void around(record.event_id)}>{t('timeline.find.around')}</button>}
        {action}
        {active && record.correction_status === 'uncorrected' &&
          <button ref={relatedAction} type="button" className="text-xs text-primary underline-offset-4 hover:underline" disabled={loading && !awaitingRelated}
            aria-expanded={Boolean(related)} onClick={() => {
              if (related) clearRelated();
              else void relate({
                anchor_event_id: record.event_id,
                source_type: widenNearby.current ? undefined : filter.current?.source_type,
                include_archived: true,
              }, invalidate);
            }}>{t(awaitingRelated ? 'timeline.find.cancelRelated' : related ? 'timeline.find.showNearby' : 'timeline.find.relatedToRecord')}</button>}
      </div>
    </article>;
  };
  const events = results?.events ?? [];
  const ranked = typeof discovery?.page === 'object' ? discovery.page : undefined;
  const candidates = ranked?.candidates ?? [];
  const availableSources = new Set(['manual_entry', ...(sources ?? []), ...installedSources, ...foundSources, ...(source ? [source] : []),
    ...candidates.map(item => item.event.source_type)].filter(Boolean));
  const exactIds = new Set(events.map(row => row.event_id));
  const extras = candidates.filter(item => !exactIds.has(item.event.event_id));
  const extraCount = extras.length;
  const onlyPossible = extraCount > 0 && extras.every(item => item.possible);
  const hasLiteral = Boolean(events.length || results?.experiences.length || results?.next_cursor);
  const showDiscovery = extraCount > 0 && (!hasLiteral || preferDiscovery);
  const empty = results && !hasLiteral && !extraCount && (!discovery || ranked)
    ? results.coverage === 'partial' || ranked?.coverage === 'partial' || ranked?.vectors === 'archive_partial'
      ? 'timeline.find.noneChecked'
      : results.experience_search === 'available' ? 'timeline.find.empty' : 'timeline.find.noRecords'
    : undefined;
  const shorter = secondQuery === undefined && results && !events.length && !results.experiences.length && results.coverage === 'complete' && !results.next_cursor
    ? searchClues(query.trim(), i18n.language) : [];
  const separate = Boolean(filter.current?.query) && events.some(isConversation) && events.some(row => !isConversation(row));
  return <Dialog open onOpenChange={open => { if (!open) { clearRelated(); onClose(); } }}>
    <DialogContent surface="timeline-reading-surface" className="flex max-h-[90vh] max-w-3xl flex-col overflow-hidden max-sm:h-full max-sm:max-h-none max-sm:rounded-none">
      <DialogHeader className="pr-12">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <DialogTitle>{t(related ? 'timeline.find.related' : nearby || initialAnchor ? 'timeline.find.around' : 'timeline.find.title')}</DialogTitle>
          {calendar && <TimelinePrivacyButton calendar/>}
        </div>
        <DialogDescription>{t(related ? 'timeline.find.relatedHint' : nearby || initialAnchor ? 'timeline.find.nearHint' : 'timeline.find.hint')}</DialogDescription>
      </DialogHeader>
      {!nearby && !initialAnchor && <form className="flex flex-wrap items-center gap-2 px-6 pb-3 text-sm"
        onSubmit={event => {event.preventDefault(); if (!invalidPair && !loading) find();}}>
        <Input type="search" maxLength={256} autoFocus aria-label={t('timeline.find.query')} placeholder={t('timeline.find.query')} value={query}
          onChange={e => {clear(); setQuery(e.target.value);}} className="min-w-36 flex-1"/>
        {secondQuery === undefined && <Button type="button" size="sm" variant="ghost"
          onClick={() => setSecondQuery('')}>{t('timeline.find.addTarget')}</Button>}
        <Button type="submit" disabled={loading || invalidPair}>{t('timeline.find.search')}</Button>
        {secondQuery !== undefined && <div className="w-full space-y-1">
          <div className="flex items-center gap-2">
            <Input type="search" maxLength={256} autoFocus aria-label={t('timeline.find.secondTarget')}
              placeholder={t('timeline.find.secondTarget')} value={secondQuery}
              onChange={e => { clear(); setSecondQuery(e.target.value); }}/>
            <Button type="button" size="icon" variant="ghost" aria-label={t('timeline.find.removeTarget')}
              onClick={() => {clear(); setSecondQuery(undefined);}}><X size={16}/></Button>
          </div>
          <p className="text-xs text-muted-foreground">{t('timeline.find.separateTargets')}</p>
        </div>}
        <div className="flex w-full flex-wrap items-end gap-2">
          <ChoiceField ariaLabel={t('timeline.find.scope')} value={scope} className="w-auto max-w-full"
            onChange={value => {clear(); setScope(value);}} options={[
              {value: 'all', label: t('timeline.find.all')},
              ...(range ? [{value: 'current', label: t('timeline.find.current')}] : []),
              {value: 'dates', label: t('timeline.find.dates')},
            ]}/>
          {scope === 'dates' && <HistoryDateRange from={startDate} until={endDate}
            onFromChange={value => {clear(); setStartDate(value);}}
            onUntilChange={value => {clear(); setEndDate(value);}}/>}
          <ChoiceField ariaLabel={t('timeline.find.source')} value={source} className="w-auto max-w-48"
            onChange={value => {clear(); setSource(value);}} options={[
              {value: '', label: t('timeline.find.sources')},
              ...Array.from(availableSources, value => ({value, label: labelForSource(value, t)})),
            ]}/>
        </div>
      </form>}
      {!nearby && targets.length > 1 && <div className="mx-6 mb-2 grid grid-cols-2 gap-1 rounded-lg bg-muted p-1"
        role="group" aria-label={t('timeline.find.byTarget')}>
        {targets.map((target, index) => <button key={target.query} type="button"
          aria-pressed={secondActive === (index === 1)} title={target.query} disabled={readingWindow}
          onClick={() => switchTarget(target, index === 1)}
          className="truncate rounded-md px-3 py-2 text-sm text-muted-foreground hover:text-foreground aria-pressed:bg-background aria-pressed:font-medium aria-pressed:text-foreground aria-pressed:shadow-sm">
          {target.query}
        </button>)}
      </div>}
      <div className="flex flex-wrap items-center gap-1 px-5 pb-1">
        {!nearby && results && discovery && hasLiteral && extraCount > 0 && <>
          <Button size="sm" variant={showDiscovery ? 'ghost' : 'secondary'} aria-pressed={!showDiscovery}
            onClick={() => { setShowDiscovery(false); scrollArea.current?.scrollTo?.(0, 0); }}>
            {t('timeline.find.literal')}
          </Button>
          <Button size="sm" variant={showDiscovery ? 'secondary' : 'ghost'} aria-pressed={showDiscovery}
            onClick={() => { setShowDiscovery(true); scrollArea.current?.scrollTo?.(0, 0); }}>
            {t(onlyPossible ? 'timeline.find.possible' : 'timeline.find.related')}<span className="tabular-nums">{extraCount}</span>
          </Button>
        </>}
        {onChoose && (nearby || results?.events.length || extraCount || selected.length) ? <Button size="sm" className="ms-auto" variant="ghost" aria-pressed={selecting} onClick={() => setSelecting(value => !value)}>
          {t(selecting ? 'timeline.find.stop' : 'timeline.find.select')}
        </Button> : null}
      </div>
      <div ref={scrollArea} className="min-h-0 flex-auto space-y-2 overflow-y-auto px-4 pb-4">
        {loading && <p role="status" className="p-3 text-sm text-muted-foreground">{t('common.loading')}</p>}
        {failed && <p role="alert" className="p-3 text-sm">{t('timeline.find.failed')}</p>}
        {(nearby ? showContext && nearby.coverage === 'partial' : (!hasLiteral || !showDiscovery) && results?.coverage === 'partial') && <p role="status" className="p-3 text-sm">{t('timeline.find.partial')}</p>}
        {nearby ? <>
          {results && <Button size="sm" variant="ghost" onClick={() => {begin('read'); clearRelated(); widenNearby.current = false; setLoading(false); setNearby(null);}}>{t('timeline.find.results')}</Button>}
          {initialAnchor && initialAnchor !== activeId && <Button variant="ghost" size="sm" disabled={loading}
            onClick={() => void around(initialAnchor)}>{t('timeline.readDay.back')}</Button>}
          {filter.current?.source_type && !widenNearby.current && <Button variant="ghost" size="sm" disabled={loading} onClick={() => {
            widenNearby.current = true;
            void around(nearby.anchor.event_id);
          }}>{t('timeline.find.clearSource')}</Button>}
          {showContext && nearby.before_cursor && <Button variant="ghost" disabled={loading} onClick={() => void around(nearby.anchor.event_id, 'before', nearby.before_cursor ?? undefined)}>{t('timeline.find.before')}</Button>}
          {showContext && nearby.before.map(row => renderRecord(row))}
          {renderRecord(nearby.anchor)}
          {showContext && !selecting && nearby.anchor.correction_status === 'uncorrected' &&
            nearby.anchor.timestamp <= Date.now() / 1000 && <ReflectionAction key={'add-note:' + nearby.anchor.event_id}
              anchor={nearby.anchor.event_id} onOriginal={id => { widenNearby.current = true; void around(id); }}/>}
          {showContext && !selecting && <SealAction key={'seal:' + nearby.anchor.event_id}
            eventId={nearby.anchor.event_id} source={nearby.anchor.source_type} onSealed={onClose}/>}
          {related && <DiscoveryRecords state={related} invalidate={invalidate} retry={() => void relate(related.request, invalidate)}
            onFeedback={() => refreshSearch(invalidate)} renderRecord={renderRecord}/>}
          {showContext && nearby.after.map(row => renderRecord(row))}
          {showContext && nearby.after_cursor && <Button variant="ghost" disabled={loading} onClick={() => void around(nearby.anchor.event_id, 'after', nearby.after_cursor ?? undefined)}>{t('timeline.find.after')}</Button>}
        </> : results && <>
          {results.experience_search === 'unavailable' && <p role="status" className="px-3 text-sm text-muted-foreground">{t('timeline.find.notSearched')}</p>}
          {discovery && !hasLiteral && extraCount > 0 && !onlyPossible &&
            <h2 className="mx-3 border-b py-2 text-sm font-medium">{t('timeline.find.related')}</h2>}
          {discovery && (showDiscovery || typeof discovery.page === 'string') && <DiscoveryRecords state={discovery} skip={exactIds}
            retry={() => void discover(discovery.request, invalidate)} renderRecord={renderRecord}/>}
          {!showDiscovery && <>
            {ranked && !extraCount && <DiscoveryCoverage page={ranked}/>}
            {results.experiences.length > 0 && <h2 className="px-3 pt-2 text-sm font-medium">{t('timeline.find.availableExperiences')}</h2>}
            {results.experiences.map(item => <Link className="block p-3 text-sm text-primary wrap-anywhere" key={item.experience_id}
              to={experiencePath(item.experience_id)} state={{calendar, eventId: item.focus_event_id ?? undefined}}>
              {t('timeline.find.openExperience')} · {item.title}
              {item.title_correction_status !== 'uncorrected' &&
                <span className="ml-2 text-xs text-muted-foreground">{t(`timeline.find.${item.title_correction_status}`)}</span>}
            </Link>)}
            {events.length > 0 && <div className="mx-3 flex items-center justify-between border-b pb-2 pt-2 text-sm">
              <h2 className="font-medium">{t(separate && !chronological ? 'timeline.find.direct' : 'timeline.find.originals')}</h2>
              {separate && <button className="text-xs text-primary hover:underline" onClick={() => setChronological(value => !value)}>
                {t(chronological ? 'timeline.find.group' : 'timeline.find.chronological')}
              </button>}
            </div>}
            {separate && !chronological ? <>
              {events.filter(row => !isConversation(row)).map(row => renderRecord(row))}
              <h2 className="mx-3 border-b py-2 text-sm font-medium">{t('timeline.find.mentioned')}</h2>
              {events.filter(isConversation).map(row => renderRecord(row))}
            </> : events.map(row => renderRecord(row))}
            {empty && <p role="status" className="p-3 text-sm">{t(empty)}</p>}
            {results.next_cursor && <Button variant="outline" disabled={loading} onClick={() => {if (filter.current && results.next_cursor) void active.read(filter.current, invalidate, rememberSources, results.next_cursor);}}>{t('timeline.find.more')}</Button>}
          </>}
          {shorter.length > 0 && <div className="flex flex-wrap items-center gap-2 px-3 text-sm">
            <span className="text-muted-foreground">{t('timeline.find.tryClues')}</span>
            {shorter.map(term => <Button key={term} variant="outline" size="sm" onClick={() => {
              setQuery(term); find(term);
            }}>{term}</Button>)}
          </div>}
        </>}
      </div>
      {onChoose && eligible.length > 0 && <div className="border-t px-5 py-3">
        {expanded && <ul className="mb-2 max-h-[18vh] overflow-auto text-sm">
          {eligible.map(item => <li key={item.event_id} className="flex items-center gap-2 py-1">
            <time className="text-xs text-muted-foreground">{dateLabel(item.timestamp)}</time>
            <span className="min-w-0 grow truncate">{item.title}</span>
            <Button variant="ghost" size="sm" aria-label={t('timeline.find.removeSelected',{title:item.title})}
              disabled={busy} onClick={() => remove(item.event_id)}><X size={16}/></Button>
          </li>)}
        </ul>}
        {eligible.length >= 5000 && <p role="status">{t('timeline.find.limit')}</p>}
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Button variant="outline" size="sm" aria-expanded={expanded} onClick={() => setExpanded(value => !value)}>
            {t('timeline.find.selected', {count:eligible.length})}
          </Button>
          <Button variant="ghost" size="sm" disabled={busy} onClick={() => {setSelected([]); setExpanded(false);}}>
            {t('timeline.find.clearSelected')}
          </Button>
          {calendar && eligible.length > 1 && <SealSelected ids={eligible.map(item => item.event_id)}
            disabled={Boolean(busy || loading)} onSealed={onClose}/>}
          <Button className="ml-auto" disabled={busy || loading} onClick={() => onChoose(eligible.map(item => item.event_id))}>
            {t('timeline.find.choose', {count:eligible.length})}
          </Button>
        </div>
      </div>}
    </DialogContent>
  </Dialog>;
}
