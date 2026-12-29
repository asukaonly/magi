import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  checkAlbumCoverage, referenceLimit, type AlbumCoverage, type AlbumScope,
} from '@/api/modules/timelineAlbum';
import { historyApi, type HistoryEvent } from '@/api/modules/timelineHistory';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { asEventHandler } from '@/utils/as-event-handler';
import { TimelinePrivacyButton } from '../TimelinePrivacy';
import { observationLabel } from '../immersive/SourceIcon';

type Props = { scope: AlbumScope; start: number; end: number };

function Summary({counts}: {counts: AlbumCoverage}) {
  const { t } = useTranslation('app');
  return <div role="status" className="space-y-2 px-6 pb-6 text-sm leading-6">
    <p className="font-medium">{t('timeline.check.matched', counts)}</p>
    <p>{t('timeline.check.losses', counts)}</p>
    <p>{t('timeline.check.model', counts)}</p>
    {counts.partial && <p>{t('timeline.find.partial')}</p>}
  </div>;
}

function Picker({ scope, start, end }: Props) {
  const { t, i18n } = useTranslation('app');
  const begin = useRequestOwner();
  const request = useRef<AbortController>();
  useEffect(() => () => request.current?.abort(), []);
  const [query, setQuery] = useState('');
  const [rows, setRows] = useState<HistoryEvent[]>();
  const [next, setNext] = useState<string | null>(null);
  const [partial, setPartial] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [counts, setCounts] = useState<AlbumCoverage>();

  const run = asEventHandler(async (action: 'find' | 'more' | 'check') => {
    if (busy || (action === 'more' && !next)) return;
    const current = begin('sample');
    setBusy(true);
    setFailed(false);
    try {
      if (action === 'check') {
        const controller = new AbortController();
        request.current = controller;
        const result = await checkAlbumCoverage(scope, selected, controller.signal);
        if (!current()) return;
        setRows(undefined);
        setSelected([]);
        setQuery('');
        setNext(null);
        setCounts(result);
      } else {
        const cursor = action === 'more' && next ? next : undefined;
        const page = await historyApi.find({query: query.trim(), start, end, include_archived: true}, cursor);
        if (!current()) return;
        if (page.events.some(row => row.timestamp < start || row.timestamp >= end) ||
            (cursor && cursor === page.next_cursor)) {
          throw new Error('Unexpected reference page');
        }
        const merged = new Map((cursor ? rows : [])?.map(row => [row.event_id, row]));
        for (const row of page.events) merged.set(row.event_id, row);
        setRows([...merged.values()]);
        setNext(page.next_cursor);
        setPartial(Boolean(cursor && partial) || page.coverage === 'partial');
      }
    } catch {
      if (current()) setFailed(true);
    } finally {
      if (current()) setBusy(false);
    }
  });

  return <DialogContent surface="timeline-reading-surface" className="flex max-h-[85vh] max-w-2xl flex-col">
    <DialogHeader className="pr-10">
      <div className="flex items-center justify-between gap-3">
        <DialogTitle>{t('timeline.check.title')}</DialogTitle>
        <TimelinePrivacyButton calendar/>
      </div>
      <DialogDescription>{t('timeline.check.hint', {limit: referenceLimit})}</DialogDescription>
    </DialogHeader>
    {counts ? <Summary counts={counts}/> : <>
      <form className="flex items-center gap-2 px-6" onSubmit={event => { event.preventDefault(); run('find'); }}>
        <Input type="search" maxLength={256} disabled={busy} aria-label={t('timeline.find.query')}
          placeholder={t('timeline.find.query')} value={query} onChange={event => {
            setQuery(event.target.value);
            setRows(undefined);
            setPartial(false);
            setNext(null);
          }}/>
        <Button type="submit" size="sm" variant="outline" disabled={busy}>{t('timeline.check.find')}</Button>
      </form>
      <div className="min-h-0 space-y-2 overflow-y-auto px-6 py-3 text-sm" aria-busy={busy}>
        {failed && <p role="alert">{t('timeline.check.failed')}</p>}
        {partial && <p>{t('timeline.find.partial')}</p>}
        {rows?.length === 0 && !next && !partial && <p>{t('timeline.find.noRecords')}</p>}
        {rows?.map(row => {
          const id = row.event_id;
          const chosen = selected.includes(id);
          const date = new Date(row.timestamp * 1000).toLocaleString(i18n.language, {dateStyle: 'medium', timeStyle: 'short'});
          return <label key={id} className="flex items-start gap-3 rounded-md py-2">
            <Checkbox checked={chosen} disabled={busy || (!chosen && selected.length >= referenceLimit)}
              onChange={() => setSelected(ids => chosen ? ids.filter(key => key !== id) : [...ids, id])}/>
            <span className="min-w-0 wrap-anywhere">
              <span className="block text-xs text-muted-foreground">
                {date} · {observationLabel(row.source_type, row.timestamp, t)}
                {row.speaker && <> · {t(`timeline.find.speaker.${row.speaker.role}`)}</>}
              </span>
              <span className="line-clamp-3">{row.content || row.title || row.summary}</span>
            </span>
          </label>;
        })}
        {next && <Button size="sm" variant="ghost" disabled={busy} onClick={() => run('more')}>{t('timeline.check.more')}</Button>}
      </div>
      <div className="flex justify-end gap-2 px-6 pb-5">
        <Button size="sm" disabled={busy || !selected.length} variant="ghost"
          onClick={() => setSelected([])}>{t('timeline.find.clearSelected')}</Button>
        <Button size="sm" disabled={busy || !selected.length}
          onClick={() => run('check')}>{t('timeline.check.submit', {total: selected.length})}</Button>
      </div>
    </>}
  </DialogContent>;
}

export function CoverageCheck(props: Props) {
  const { t } = useTranslation('app');
  const [open, setOpen] = useState(false);
  return <>
    <button type="button" className="ml-auto text-xs text-muted-foreground hover:underline" onClick={() => setOpen(true)}>
      {t('timeline.check.title')}
    </button>
    <Dialog open={open} onOpenChange={setOpen}>{open && <Picker {...props}/>}</Dialog>
  </>;
}
