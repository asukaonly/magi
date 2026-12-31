import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { requestAlbum, type AlbumScope, type AlbumView, type PhotoAccount } from '@/api/modules/timelineAlbum';
import { Button } from '@/components/ui/button';
import { monthKeyForDate } from '@/domain/timeline/calendarWindow';
import { PhotoPermissions } from '../experiences/photos/PhotoSettings';
import type { ExperiencePhotos } from '../experiences/photos/useExperiencePhotos';
import type { MonthWindow } from './MonthCalendar';
import { CoverageCheck } from './CoverageCheck';

type Mode = 'local' | 'select' | 'compare';
interface Props extends MonthWindow {
  initial: AlbumScope;
  blind: boolean;
  photos: ExperiencePhotos;
  accounts: PhotoAccount[];
  onCancel: () => void;
  onConfirm: (scope: AlbumScope, mode: Mode, token?: string) => void;
  onTrial: (month:string) => void;
}

export function AlbumOptions({initial, start, end, blind, accounts, photos, onCancel, onConfirm, onTrial}: Props) {
  const {t} = useTranslation('app');
  const [web, setWeb] = useState(initial.include_web);
  const [history, setHistory] = useState(initial.compare_history);
  const [chat, setChat] = useState(initial.include_chat);
  const [mode, setMode] = useState<Mode>(blind ? 'compare' : 'local');
  const [trial, setTrial] = useState('');
  const scope = {...initial, include_chat:chat, include_web:web, compare_history:history};
  const key = JSON.stringify(scope);
  const [preview, setPreview] = useState<{key: string; view?:AlbumView}>();
  const [expired, setExpired] = useState(false);
  const [retry, setRetry] = useState(0);
  const model = mode !== 'local';

  useEffect(() => {
    setPreview(undefined);
    setExpired(false);
    if (!model) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      requestAlbum({...initial, include_chat:chat, include_web:web, compare_history:history}, {intent:'prepare'}, start, end, controller.signal).then(
        view => { if (!controller.signal.aborted) setPreview({key,view}); },
        () => { if (!controller.signal.aborted) setPreview({key}); },
      );
    }, 150);
    const deadline = window.setTimeout(() => setExpired(true), 280_000);
    return () => { clearTimeout(timer); clearTimeout(deadline); controller.abort(); };
  }, [key, initial, chat, web, history, start, end, model, retry]);
  const ready = preview?.key === key ? preview : undefined;
  const offer = expired ? null : ready?.view?.offer;
  const choices = ready?.view?.photo_accounts ?? accounts;

  return <section aria-label={t(initial.recent_through ? 'timeline.album.recentArrange' : 'timeline.album.arrange')} className="my-6 rounded-xl border border-border/70 bg-muted/20 p-5">
    <div className="space-y-4 text-sm leading-6">
      <p className="text-muted-foreground">{t(initial.import_job_id ? 'timeline.album.importScope' : 'timeline.album.localScope')}</p>
      {!initial.import_job_id && <label className="flex items-center gap-2.5">
        <input type="checkbox" checked={chat} onChange={event => setChat(event.currentTarget.checked)}/>
        {t(initial.recent_through ? 'timeline.album.recentChat' : 'timeline.album.chat')}
      </label>}
      {!initial.import_job_id && <label className="flex items-center gap-2.5">
        <input type="checkbox" checked={web} onChange={event => setWeb(event.currentTarget.checked)}/>
        {t('timeline.album.web')}
      </label>}
      {!initial.import_job_id && !initial.recent_through && <label className="flex items-center gap-2.5">
        <input type="checkbox" checked={history} onChange={event => setHistory(event.currentTarget.checked)}/>
        {t('timeline.album.history')}
      </label>}
      {!initial.import_job_id && <PhotoPermissions photos={photos} candidates={choices}/>}
      <label className="flex items-center gap-2.5">
        <input type="checkbox" checked={model} onChange={e => setMode(e.currentTarget.checked ? 'select' : 'local')}/>
        {t('timeline.album.model')}
      </label>
      {model && <div className="space-y-3 border-l-2 border-border pl-4">
        <div role="status" className="text-sm">
          {offer ? <>
            <p className="font-medium wrap-anywhere">{t(offer.local ? 'timeline.album.localRecipient' : 'timeline.album.remoteRecipient', {
              recipient:offer.recipient, count:offer.count,
            })}</p>
            <p className="mt-1 text-xs leading-5 text-muted-foreground">{t('timeline.album.egress')}</p>
            {offer.rounds === 2 && <p className="mt-1 text-xs leading-5 text-muted-foreground">
              {t('timeline.album.twice')}
            </p>}
          </> : <p>{t(expired ? 'timeline.album.expired' : ready ? 'timeline.album.noModel' : 'common.loading')}{' '}
            {(expired || ready) && <button type="button" className="underline" onClick={() => {setPreview(undefined);setRetry(value => value+1);}}>
              {t('timeline.review.retry')}
            </button>}
          </p>}
        </div>
        <label className="flex items-center gap-2.5">
          <input type="checkbox" checked={mode==='compare'} onChange={e => setMode(e.currentTarget.checked ? 'compare' : 'select')}/>
          {t('timeline.album.compare')}
        </label>
        {mode === 'compare' && !initial.import_job_id && <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <input type="month" value={trial} max={monthKeyForDate(Date.now()/1000)}
            aria-label={t('timeline.album.another')} className="rounded border bg-background px-2 py-1"
            onChange={e => setTrial(e.currentTarget.value)}/>
          <Button type="button" variant="ghost" size="sm" disabled={!trial || trial === initial.month || trial > monthKeyForDate(Date.now()/1000)}
            onClick={() => onTrial(trial)}>{t('timeline.album.another')}</Button>
        </div>}
      </div>}
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" size="sm" disabled={model && !offer} onClick={() => onConfirm(scope, mode, offer?.token)}>
          {t(!model ? 'timeline.album.apply' : offer?.rounds === 2 ? 'timeline.album.sendTwice' : 'timeline.album.send')}
        </Button>
        <Button type="button" size="sm" variant="ghost" onClick={onCancel}>{t('common.cancel')}</Button>
        {!model && !blind && !initial.import_job_id &&
          <CoverageCheck key={key} scope={scope} start={start} end={end}/>}
      </div>
    </div>
  </section>;
}
