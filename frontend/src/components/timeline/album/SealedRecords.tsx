import { Archive } from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import {
  openSealed, releaseSealed, sealOriginal, sealedPage,
  type OpenedItem, type SealedItem, type SealedPage,
} from '@/api/modules/timelineSeals';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from '@/components/ui/dialog';
import { APP_EVENTS, dispatchCustomAppEvent } from '@/constants/events';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { asEventHandler } from '@/utils/as-event-handler';
import { TimelinePrivacyButton } from '../TimelinePrivacy';
import { observationLabel } from '../immersive/SourceIcon';

interface Target { eventId: string; source: string }

function changed() {
  dispatchCustomAppEvent(APP_EVENTS.CENTER_STATE_CHANGED, { resource: 'memory' });
}

export function SealDialog({ eventId, source, onCancel, onSealed }: Target & {onCancel: () => void; onSealed: () => void}) {
  const { t } = useTranslation('app');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const begin = useRequestOwner(eventId);
  const submit = asEventHandler(async () => {
    if (busy) return;
    const current = begin('seal');
    setBusy(true);
    try {
      await sealOriginal(eventId);
      if (!current()) return;
      onSealed();
      changed();
      toast.success(t('timeline.seal.done'));
    } catch {
      if (current()) { setError(true); setBusy(false); }
    }
  });
  return <Dialog open onOpenChange={open => { if (!open && !busy) onCancel(); }}>
    <DialogContent surface="timeline-reading-surface" className="max-w-md">
      <DialogHeader>
        <DialogTitle>{t('timeline.seal.title')}</DialogTitle>
        <DialogDescription>{t('timeline.seal.description')}</DialogDescription>
      </DialogHeader>
      {source === 'chat' && <p className="text-sm">{t('timeline.seal.turn')}</p>}
      <p className="text-sm text-muted-foreground">{t('timeline.seal.remains')}</p>
      {error && <p role="alert">{t('timeline.seal.error')}</p>}
      <div className="flex flex-wrap justify-end gap-2">
        <Button type="button" variant="outline" disabled={busy} onClick={onCancel}>{t('timeline.seal.cancel')}</Button>
        <Button type="button" disabled={busy} onClick={submit}>{t('timeline.seal.action')}</Button>
      </div>
    </DialogContent>
  </Dialog>;
}

export function SealAction({eventId, source, onSealed}: Target & {onSealed: () => void}) {
  const { t } = useTranslation('app');
  const [open, setOpen] = useState(false);
  return <>
    <button type="button" className="ml-3 inline-flex items-center gap-1 text-sm text-muted-foreground hover:underline"
      onClick={() => setOpen(true)}><Archive aria-hidden className="size-4"/>{t('timeline.seal.action')}</button>
    {open && <SealDialog eventId={eventId} source={source} onCancel={() => setOpen(false)} onSealed={onSealed}/>}
  </>;
}

function Shelf({ close }: { close: () => void }) {
  const { t, i18n } = useTranslation('app');
  const begin = useRequestOwner();
  const [page, setPage] = useState<SealedPage>();
  const [opened, setOpened] = useState<OpenedItem>();
  const [confirm, setConfirm] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const request = useRef<AbortController>();

  const load = useCallback(async (before: string | null, item?: SealedItem) => {
    const current = begin('shelf');
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setOpened(undefined);
    setConfirm(undefined);
    setFailed(false);
    setBusy(true);
    try {
      if (item) {
        const fresh = await openSealed(item, controller.signal);
        if (current()) setOpened(fresh);
      } else {
        const result = await sealedPage(before, controller.signal);
        if (current()) setPage(prev => before && prev ?
          { ...result, items: [...prev.items, ...result.items] } : result);
      }
    } catch {
      if (current()) { setPage(undefined); setFailed(true); }
    } finally {
      if (current()) setBusy(false);
    }
  }, [begin]);
  useEffect(() => {
    void load(null);
    return () => request.current?.abort();
  }, [load]);
  useTimelineInvalidation(() => {
    begin('shelf');
    request.current?.abort();
    setOpened(undefined);
    setPage(undefined);
    close();
  }, {includePlugins: true});

  const release = async (item: SealedItem) => {
    if (busy || confirm !== item.seal_id) return;
    const current = begin('shelf');
    setBusy(true);
    setOpened(undefined);
    try {
      await releaseSealed(item);
      if (!current()) return;
      close();
      changed();
      toast.success(t('timeline.seal.released'));
    } catch {
      if (current()) { setFailed(true); setBusy(false); setPage(undefined); }
    }
  };
  return <DialogContent surface="timeline-reading-surface" className="flex max-h-[85vh] max-w-xl flex-col">
    <DialogHeader className="pr-8">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <DialogTitle>{t('timeline.seal.shelf')}</DialogTitle>
        <TimelinePrivacyButton calendar/>
      </div>
      <DialogDescription>{t('timeline.seal.hint')}</DialogDescription>
    </DialogHeader>
    <div className="min-h-0 overflow-auto text-sm" aria-busy={busy}>
      {failed && <p role="alert">{t('timeline.seal.error')}</p>}
      {busy && <p role="status">{t('timeline.loading')}</p>}
      {page && !page.items.length && <p>{t('timeline.seal.empty')}</p>}
      <ol className="divide-y divide-border/60">
        {page?.items.map(item => {
          const current = opened?.seal_id === item.seal_id ? opened : undefined;
          const date = new Date(item.timestamp * 1000).toLocaleString(i18n.language, {dateStyle:'medium', timeStyle:'short'});
          const source = item.source === 'history_import' ? t('timeline.album.imported') :
            observationLabel(item.source, item.timestamp, t);
          return <li key={item.seal_id} className="space-y-3 py-4">
            <div className="flex flex-wrap items-center gap-3">
              <span className="mr-auto">{date} · {source}</span>
              <button type="button" disabled={busy} aria-expanded={!!current}
                onClick={asEventHandler(() => current ? setOpened(undefined) : load(null, item))}
                className="text-primary hover:underline">{t(current ? 'timeline.seal.hide' : 'timeline.seal.open')}</button>
              <button type="button" disabled={busy} onClick={() => {setOpened(undefined);setConfirm(item.seal_id);}}
                className="text-muted-foreground hover:underline">{t('timeline.seal.restore')}</button>
            </div>
            {current && <div className="space-y-2 border-l pl-4 leading-6">
              {current.correction_status !== 'uncorrected' && <p>{t('timeline.seal.unknown')}</p>}
              <p className="whitespace-pre-wrap wrap-anywhere">{current.content || t('timeline.seal.noText')}</p>
            </div>}
            {confirm === item.seal_id && <div className="space-y-3">
              <p>{t('timeline.seal.restoring')}</p>
              <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => setConfirm(undefined)}>
                {t('timeline.seal.cancel')}
              </Button>
              <Button type="button" size="sm" className="ml-2" disabled={busy} onClick={asEventHandler(() => release(item))}>
                {t('timeline.seal.confirm')}
              </Button>
            </div>}
          </li>;
        })}
      </ol>
      {page?.next_cursor && <Button type="button" variant="ghost" disabled={busy}
        onClick={asEventHandler(() => load(page.next_cursor))}>{t('timeline.seal.more')}</Button>}
    </div>
  </DialogContent>;
}

export function SealedRecords() {
  const { t } = useTranslation('app');
  const [open, setOpen] = useState(false);
  return <Dialog open={open} onOpenChange={setOpen}>
    <DialogTrigger asChild>
      <button type="button" className="shrink-0 rounded-md p-2 text-muted-foreground hover:bg-muted hover:text-foreground"
        onMouseDown={e => e.stopPropagation()} aria-label={t('timeline.seal.shelf')} title={t('timeline.seal.shelf')}>
        <Archive className="size-4" aria-hidden/>
      </button>
    </DialogTrigger>
    {open && <Shelf close={() => setOpen(false)}/>}
  </Dialog>;
}
