import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { experienceApi, type Annotations, type ExperienceAction, type ExperienceDetail } from '@/api/modules/timelineExperiences';
import { useAppNavigate } from '@/hooks/useAppNavigate';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { SourceIconProvider } from '@/components/timeline/immersive/SourceIconProvider';
import { ExperienceHero } from '@/components/timeline/experiences/ExperienceHero';
import { CoverControls, ReturnLink, titleOf } from '@/components/timeline/experiences/Common';
import { useTimelineState } from '@/components/timeline/experiences/navigation';
import { writeError } from '@/components/timeline/experiences/useStartDraft';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { formatMemoryTimeRange } from '@/utils/memory-time';
import { resolveTimelineAssetUrl } from '@/utils/timelineAssetUrl';
import { Members } from './Members';

export default function ExperienceDetailPage() {
  const {id} = useParams();
  const {hidden} = useTimelineState();
  return id ? <SourceIconProvider><Detail key={id + String(hidden)} id={id} hidden={hidden === true}/></SourceIconProvider> : null;
}

type LocalEdit = { title: string; note: string; revision: string };
function Detail({id, hidden}: {id: string; hidden: boolean}) {
  const {t, i18n} = useTranslation('app');
  const {calendar} = useTimelineState();
  const navigate = useAppNavigate();
  const begin = useRequestOwner();
  const [item, setItem] = useState<ExperienceDetail>();
  const [editing, setEditing] = useState<LocalEdit>();
  const [confirm, setConfirm] = useState<'delete'>();
  const [error, setError] = useState<ReturnType<typeof writeError>>();
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const writing = useRef(false);
  const reset = useCallback(() => {
    begin('read'); begin('write'); setItem(undefined); setEditing(undefined); setConfirm(undefined);
    writing.current = false; setBusy(false); setLoading(true);
  }, [begin]);
  const load = useCallback(async () => {
    if (writing.current) return;
    const current = begin('read');
    try {
      const next = await experienceApi.get(id, hidden);
      if (current()) {setItem(next); setError(undefined);}
    } catch (err) {
      if (!current()) return;
      setItem(undefined); setEditing(undefined); setConfirm(undefined); setError(writeError(err));
    } finally { if (current()) setLoading(false); }
  }, [begin, id, hidden]);
  useEffect(() => {void load();}, [load]);
  useTimelineInvalidation(reset);
  useCenterRefresh(load, ['timeline', 'memory', 'sources', 'chat']);
  useEffect(() => { setConfirm(undefined); }, [item?.structure_revision, item?.annotation_revision, item?.decision_revision]);
  useEffect(() => {
    if (item?.review_status !== 'queued' || busy || editing || confirm) return;
    const timer = window.setTimeout(() => void load(), 3000);
    return () => window.clearTimeout(timer);
  }, [item, busy, editing, confirm, load]);
  const write = async (mutation: () => Promise<ExperienceDetail | 'refresh' | 'leave' | 'queued'>) => {
    if (writing.current) return;
    writing.current = true;
    const current = begin('write');
    begin('read');
    setBusy(true); setError(undefined); setConfirm(undefined);
    try {
      const next = await mutation();
      if (!current()) return;
      if (next === 'leave') {
        navigate(calendar ? '/timeline' : '/timeline/experiences', {replace:true, state:{calendar}});
      } else if (next === 'refresh' || next === 'queued') {
        if (next === 'queued') toast.success(t('timeline.curate.queued'));
        setItem(undefined); setLoading(true); writing.current = false;
        await load();
      } else {
        setItem(next); setEditing(undefined);
      }
    } catch (err) {
      if (!current()) return;
      const kind = writeError(err);
      if (kind === 'unavailable') {setItem(undefined); setEditing(undefined);}
      setError(kind);
    } finally {
      if (current()) {writing.current = false; setBusy(false);}
    }
  };
  if (!item) return <main className="mx-auto max-w-[860px] space-y-5 p-6"><ReturnLink/>
    {loading ? <p role="status">{t('common.loading')}</p> : <p role="alert">{t(`timeline.curate.${error ?? 'unavailable'}`)}
      <Button variant="ghost" size="sm" onClick={() => void load()}>{t('timeline.review.retry')}</Button></p>}
  </main>;
  const apply = (change: ExperienceAction) => {
    void write(async () => {
      await experienceApi.apply(item, change, crypto.randomUUID());
      return ['unhide', 'hide', 'delete'].includes(change.action) ? 'leave' : 'refresh';
    });
  };
  const review = (action: 'accept' | 'reject' | 'request') => {
    void write(async () => {
      const result = await experienceApi.review(item, action, crypto.randomUUID());
      return result.task_id ? 'queued' : 'refresh';
    });
  };
  const annotate = (changes: Annotations) => void write(() => experienceApi.annotate(item, changes));
  const title = titleOf(item, t('timeline.curate.untitled'));
  const cover = resolveTimelineAssetUrl(item.user_cover_asset_ref);
  const conflict = editing && editing.revision !== item.annotation_revision;
  const disabled = busy || !!editing;
  const completed = item.progress === 'completed';
  return <main className="memory-theme-surface h-full overflow-y-auto">
    <div className="mx-auto max-w-[960px] space-y-6 px-5 py-6 sm:px-8">
      <ReturnLink/>
      <ExperienceHero title={title} coverUrl={cover} variant="inline"
        eyebrow={t(`timeline.curate.filters.${item.status === 'hidden' ? 'hidden' : item.progress}`)}
        metadata={formatMemoryTimeRange(item.time_start, item.time_end, i18n.language)}
        recapLabel={t('timeline.curate.note')} recap={item.user_note || t('timeline.curate.noNote')}
        actions={item.status !== 'hidden' && <>
          <Button size="sm" variant="outline" disabled={disabled} onClick={() => setEditing({
            title: item.user_label ?? '', note: item.user_note ?? '', revision: item.annotation_revision,
          })}>{t('timeline.curate.edit')}</Button>
          <Button size="sm" variant="outline" disabled={disabled} onClick={() => annotate({user_pinned: !item.user_pinned})}>
            {t(item.user_pinned ? 'timeline.curate.unpin' : 'timeline.curate.pin')}
          </Button>
          <CoverControls disabled={disabled} hasCover={!!cover} clear={() => annotate({clear_cover:true})}
            upload={file => void write(() => experienceApi.upload(item, file))}/>
        </>}/>
      {(error || conflict) && <div role="alert" className="rounded-md border p-3 text-sm">
        <p>{t(`timeline.curate.${conflict ? 'conflict' : error}`)}</p>
        <Button size="sm" variant="outline" className="mt-2" onClick={() => {setEditing(undefined); void load();}}>{t('timeline.curate.reload')}</Button>
      </div>}
      {editing && <fieldset disabled={busy} className="space-y-4 rounded-lg border p-4 text-sm">
        <label className="block">{t('timeline.curate.name')}
          <Input maxLength={200} value={editing.title} className="mt-2" onChange={e => setEditing({...editing, title:e.target.value})}/>
        </label>
        <label className="block">{t('timeline.curate.note')}
          <Textarea maxLength={10000} value={editing.note} className="mt-2" onChange={e => setEditing({...editing, note:e.target.value})}/>
        </label>
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={() => {setEditing(undefined); setError(undefined);}}>{t('common.cancel')}</Button>
          <Button disabled={conflict || error === 'conflict'} onClick={() => annotate({
            ...(editing.title !== (item.user_label ?? '') ? {user_label:editing.title} : {}),
            ...(editing.note !== (item.user_note ?? '') ? {user_note:editing.note} : {}),
          })}>{t('common.save')}</Button>
        </div>
      </fieldset>}
      <section className="flex flex-wrap gap-2">
        {item.status === 'active' && <Button size="sm" disabled={disabled} variant="outline" onClick={() => apply({action:completed ? 'reopen' : 'complete'})}>
          {t(completed ? 'timeline.curate.reopen' : 'timeline.curate.complete')}
        </Button>}
        <Button size="sm" disabled={disabled} variant="outline" onClick={() => apply({action:item.status === 'hidden' ? 'unhide' : 'hide'})}>
          {t(item.status === 'hidden' ? 'timeline.curate.unhide' : 'timeline.curate.hide')}
        </Button>
        {item.status === 'active' && <Button size="sm" disabled={disabled} variant="ghost"  className="text-destructive" onClick={() => setConfirm('delete')}>{t('timeline.curate.delete')}</Button>}
      </section>
      {confirm === 'delete' && <div role="alert" className="space-y-3 rounded-lg border border-destructive/40 p-4 text-sm">
        <p>{t('timeline.curate.deleteHint',{title,count:item.source_event_count})}</p>
        <Button size="sm" variant="ghost" onClick={() => setConfirm(undefined)}>{t('common.cancel')}</Button>
        <Button size="sm" disabled={disabled} variant="destructive" onClick={() => apply({action:'delete', confirmed:true})}>{t('timeline.curate.confirmDelete')}</Button>
      </div>}
      <Members key={item.structure_revision} item={item} apply={apply} disabled={disabled}/>
      {item.status === 'active' && <Review key={item.version} item={item} disabled={disabled} onAction={review}/>}
    </div>
  </main>;
}

function Review({item, disabled, onAction}: {
  item: ExperienceDetail; disabled: boolean; onAction: (action: 'request' | 'accept' | 'reject') => void;
}) {
  const {t} = useTranslation('app');
  const [state, setState] = useState<'idle' | 'loading' | 'confirm' | 'disabled' | 'error'>('idle');
  const begin = useRequestOwner();
  const check = async () => {
    const current = begin('settings');
    setState('loading');
    try {
      const settings = await experienceApi.organization();
      if (current()) setState(settings.enabled && settings.model_enabled ? 'confirm' : 'disabled');
    } catch {
      if (current()) setState('error');
    }
  };
  const explanation = item.review_rejected ? null : item.experience_review?.content;
  const queued = item.review_status === 'queued';
  const failed = item.review_status === 'failed' || state === 'error';
  return <section className="space-y-3 border-t pt-5">
    <h2 className="font-semibold">{t('timeline.curate.system')}</h2>
    {explanation && <p className="whitespace-pre-wrap text-sm leading-6 wrap-anywhere">{explanation}</p>}
    {queued && <p role="status" className="text-sm">{t('timeline.curate.queued')}</p>}
    {failed && <p role="alert" className="text-sm">{t('timeline.curate.reviewFailed')}</p>}
    <div className="flex flex-wrap gap-2">
      {explanation && !item.review_preview && <Button variant="outline" size="sm" disabled={disabled} onClick={() => onAction('reject')}>{t('timeline.curate.reject')}</Button>}
      {!queued && !item.review_preview && state !== 'confirm' && state !== 'disabled' &&
        <Button variant="outline" size="sm" disabled={disabled || state === 'loading'} onClick={() => void check()}>
          {t(failed ? 'timeline.review.retry' : 'timeline.curate.request')}
        </Button>}
    </div>
    {state === 'disabled' && <Link className="text-sm text-primary underline" to="/timeline/experiences" state={{settings:true}}>
      {t('timeline.curate.enableModel')}
    </Link>}
    {state === 'confirm' && <div className="space-y-3 text-sm">
      <p>{t('timeline.curate.modelHint')}</p>
      <Button variant="ghost" size="sm" onClick={() => setState('idle')}>{t('common.cancel')}</Button>
      <Button size="sm" disabled={disabled} onClick={() => {setState('idle'); onAction('request');}}>{t('timeline.curate.generate')}</Button>
    </div>}
    {item.review_preview && <div className="space-y-2 rounded-md bg-muted p-4 text-sm">
      <h3>{t('timeline.curate.preview')}</h3>
      <p className="whitespace-pre-wrap wrap-anywhere">{item.review_preview.content}</p>
      <div className="flex flex-wrap gap-2">
        <Button disabled={disabled} size="sm" onClick={() => onAction('accept')}>{t('timeline.curate.accept')}</Button>
        <Button disabled={disabled} size="sm" variant="ghost" onClick={() => onAction('reject')}>{t('timeline.curate.reject')}</Button>
      </div>
    </div>}
  </section>;
}
