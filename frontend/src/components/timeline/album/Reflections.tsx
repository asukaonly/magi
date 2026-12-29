import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { PencilLine } from 'lucide-react';
import {
  detachReflection, readReflections, writeReflection, type LinkedNote, type LinkedNotes,
} from '@/api/modules/timelineReflections';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { asEventHandler } from '@/utils/as-event-handler';

interface Props {
  anchor: string;
  onOriginal: (id: string) => void;
}

export function ReflectionAction({ anchor, onOriginal }: Props) {
  const { t } = useTranslation('app');
  const [open, setOpen] = useState(false);
  return open ? <Reflections anchor={anchor} onOriginal={onOriginal} onClose={() => setOpen(false)}/> :
    <button type="button" className="my-2 inline-flex items-center gap-2 text-sm text-muted-foreground hover:text-foreground"
      onClick={() => setOpen(true)}>
      <PencilLine aria-hidden className="size-4"/>{t('timeline.linkedNotes.open')}
      <span aria-hidden>·</span>{t('timeline.linkedNotes.show')}
    </button>;
}

export function Reflections({ anchor, onOriginal, onClose }: Props & { onClose: () => void }) {
  const { t, i18n } = useTranslation('app');
  const [page, setPage] = useState<LinkedNotes>();
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<'saved'|'pending'|'removed'|'failed'>();
  const [draft, setDraft] = useState('');
  const [confirm, setConfirm] = useState<string>();
  const [collapsed, setCollapsed] = useState(false);
  const begin = useRequestOwner(anchor);
  const identity = useRef<{ text: string; id: string } | undefined>(undefined);
  const refresh = useCallback(async (signal?: AbortSignal) => {
    const current = begin('links');
    setFailed(false);
    setPage(undefined);
    try {
      const result = await readReflections(anchor, signal);
      if (current()) setPage(result);
    } catch {
      if (current() && !signal?.aborted) setFailed(true);
    }
  }, [anchor, begin]);
  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    return () => controller.abort();
  }, [refresh]);

  const change = async (link?: LinkedNote) => {
    const text = draft.trim();
    if (busy || !page || (!link && !text)) return;
    const current = begin('edit');
    setBusy(true);
    setStatus(undefined);
    try {
      if (link) {
        await detachReflection(link);
        if (!current()) return;
        setStatus('removed');
      } else {
        if (identity.current?.text !== text) identity.current = { text, id: 'me-' + crypto.randomUUID() };
        const receipt = await writeReflection(anchor, identity.current.id, text);
        if (!current()) return;
        identity.current = undefined;
        setDraft('');
        setStatus(receipt.memory_status === 'ready' ? 'saved' : 'pending');
      }
    } catch {
      if (current()) setStatus('failed');
    } finally {
      if (current()) {
        setConfirm(undefined);
        await refresh();
        if (current()) setBusy(false);
      }
    }
  };

  if (collapsed) return <Button size="sm" variant="ghost" onClick={() => setCollapsed(false)}>
    {t('timeline.linkedNotes.resume')}
  </Button>;
  return <section aria-label={t('timeline.linkedNotes.open')} className="my-3 space-y-3 border-l-2 border-primary/30 pl-4 text-sm">
    {page?.items.map(row => {
      const forward = row.original_id === anchor;
      const date = new Date(1000 * (forward ? row.note_at : row.original_at)).toLocaleDateString(i18n.language, { dateStyle: 'medium' });
      return <div key={row.entry_id} className="space-y-1">
        <div className="flex flex-wrap items-center gap-3">
          <button type="button" disabled={busy} className="text-primary hover:underline"
            onClick={() => onOriginal(forward ? row.note_id : row.original_id)}>
            {t(forward ? 'timeline.linkedNotes.note' : 'timeline.linkedNotes.source', { date })}
          </button>
          {confirm === row.entry_id ? <>
            <Button type="button" size="sm" disabled={busy} onClick={asEventHandler(() => change(row))}>{t('timeline.linkedNotes.confirm')}</Button>
            <button type="button" disabled={busy} onClick={() => setConfirm(undefined)}>{t('timeline.linkedNotes.cancel')}</button>
          </> : <button type="button" disabled={busy} className="text-xs text-muted-foreground hover:underline"
            onClick={() => setConfirm(row.entry_id)}>{t('timeline.linkedNotes.unlink')}</button>}
        </div>
        {row.comment && <p className="whitespace-pre-wrap wrap-anywhere leading-6">{row.comment}</p>}
      </div>;
    })}
    {page?.partial && <p>{t('timeline.linkedNotes.partial')}</p>}
    {failed && <p role="alert">{t('timeline.linkedNotes.failedRead')}{' '}
      <button type="button" onClick={asEventHandler(() => refresh())} className="underline">{t('timeline.linkedNotes.retry')}</button>
    </p>}
    <label className="block space-y-2">
      <span>{t('timeline.linkedNotes.label')}</span>
      <Textarea rows={2} maxLength={1000} value={draft} disabled={busy} onChange={event => setDraft(event.target.value)}/>
    </label>
    <p className="text-xs leading-5 text-muted-foreground">{t('timeline.linkedNotes.hint')}</p>
    <div className="flex flex-wrap items-center gap-3">
      <Button type="button" size="sm" onClick={asEventHandler(() => change())} disabled={!draft.trim() || !page || busy}>
        {t('timeline.linkedNotes.save')}
      </Button>
      {draft && <button type="button" disabled={busy} onClick={onClose}>{t('timeline.linkedNotes.discard')}</button>}
      <button type="button" disabled={busy} className="text-muted-foreground hover:underline"
        onClick={draft ? () => setCollapsed(true) : onClose}>
        {t(draft ? 'timeline.linkedNotes.collapse' : 'timeline.linkedNotes.hide')}
      </button>
    </div>
    {status && <p role={status === 'failed' ? 'alert' : 'status'}>{t('timeline.linkedNotes.' + status)}</p>}
  </section>;
}
