import { useState } from 'react';
import { Link, useParams } from 'react-router';
import { useTranslation } from 'react-i18next';
import { experienceApi, type Annotations, type ExperienceAction, type ExperienceDetail } from '@/api/modules/timelineExperiences';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { SourceIconProvider } from '@/components/timeline/immersive/SourceIconProvider';
import { ExperienceHero } from '@/components/timeline/experiences/ExperienceHero';
import { CoverControls, ReturnLink, titleOf } from '@/components/timeline/experiences/Common';
import { useTimelineState } from '@/components/timeline/experiences/navigation';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { formatMemoryTimeRange } from '@/utils/memory-time';
import { resolveTimelineAssetUrl } from '@/utils/timelineAssetUrl';
import { useExperienceEditor } from './useExperienceEditor';
import { Members } from './Members';

export default function ExperienceDetailPage() {
  const {id} = useParams();
  const {hidden} = useTimelineState();
  return id ? <SourceIconProvider><Detail key={id + String(hidden)} id={id} hidden={hidden === true}/></SourceIconProvider> : null;
}

function Detail({id, hidden}: {id: string; hidden: boolean}) {
  const {t, i18n} = useTranslation('app');
  const {
    item, editing, chapters, editAnnotation, editChapters, busy, loading, error, conflict,
    chapterConflict, confirm, setConfirm, write, retry, reload, cancel, continueEditing,
  } = useExperienceEditor(id, hidden);
  if (!item) return <main className="mx-auto max-w-[860px] space-y-5 p-6"><ReturnLink/>
    {loading ? <p role="status">{t('common.loading')}</p> : <p role="alert">{t(`timeline.curate.${error === 'editInterrupted' ? 'failed' : error ?? 'unavailable'}`)}
      <Button variant="ghost" size="sm" onClick={retry}>{t('timeline.review.retry')}</Button></p>}
  </main>;
  const apply = (change: ExperienceAction) => {
    const key = crypto.randomUUID();
    void write(async () => {
      await experienceApi.apply(item, change, key);
      return ['unhide', 'hide', 'delete'].includes(change.action) ? 'leave' : 'refresh';
    });
  };
  const review = (action: 'accept' | 'reject' | 'request') => {
    const key = crypto.randomUUID();
    void write(async () => {
      const result = await experienceApi.review(item, action, key);
      return result.task_id ? 'queued' : 'refresh';
    });
  };
  const annotate = (changes: Annotations) => void write(() => experienceApi.annotate(item, changes));
  const title = titleOf(item, t('timeline.curate.untitled'));
  const cover = resolveTimelineAssetUrl(item.user_cover_asset_ref);
  const disabled = busy || !!editing || !!chapters;
  const changes: Annotations = {};
  if (editing?.title !== undefined && editing.title !== (item.user_label ?? '')) changes.user_label = editing.title;
  if (editing?.note !== undefined && editing.note !== (item.user_note ?? '')) changes.user_note = editing.note;
  const completed = item.progress === 'completed';
  return <main className="memory-theme-surface h-full overflow-y-auto">
    <div className="mx-auto max-w-[960px] space-y-6 px-5 py-6 sm:px-8">
      <ReturnLink/>
      <ExperienceHero title={title} coverUrl={cover} variant="inline"
        eyebrow={t(`timeline.curate.filters.${item.status === 'hidden' ? 'hidden' : item.progress}`)}
        metadata={formatMemoryTimeRange(item.time_start, item.time_end, i18n.language)}
        recapLabel={t('timeline.curate.note')} recap={item.user_note || t('timeline.curate.noNote')}
        actions={item.status !== 'hidden' && <>
          <Button size="sm" variant="outline" disabled={disabled} onClick={() => editAnnotation({})}>{t('timeline.curate.edit')}</Button>
          <Button size="sm" variant="outline" disabled={disabled} onClick={() => annotate({user_pinned: !item.user_pinned})}>
            {t(item.user_pinned ? 'timeline.curate.unpin' : 'timeline.curate.pin')}
          </Button>
          <CoverControls disabled={disabled} hasCover={!!cover} clear={() => annotate({clear_cover:true})}
            upload={file => void write(() => experienceApi.upload(item, file))}/>
        </>}/>
      {(error || conflict) && <div role="alert" className="rounded-md border p-3 text-sm">
        <p>{t(`timeline.curate.${chapterConflict ? 'chapterConflict' : conflict ? 'conflict' : error}`)}</p>
        {conflict ? <div className="mt-2 flex flex-wrap gap-2">
          {(editing || chapters) && <Button size="sm" disabled={busy} onClick={continueEditing}>{t('timeline.curate.continueEditing')}</Button>}
          <Button size="sm" disabled={busy} variant="outline" onClick={reload}>{t('timeline.curate.reload')}</Button>
        </div> : error !== 'invalid' && <Button size="sm" variant="outline" className="mt-2" disabled={busy} onClick={retry}>{t('timeline.review.retry')}</Button>}
      </div>}
      {editing && <fieldset disabled={busy} className="space-y-4 rounded-lg border p-4 text-sm">
        <label className="block">{t('timeline.curate.name')}
          <Input maxLength={200} value={editing.title ?? item.user_label ?? ''} className="mt-2" onChange={e => editAnnotation({title:e.target.value})}/>
        </label>
        <label className="block">{t('timeline.curate.note')}
          <Textarea maxLength={10000} value={editing.note ?? item.user_note ?? ''} className="mt-2" onChange={e => editAnnotation({note:e.target.value})}/>
        </label>
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={cancel}>{t('common.cancel')}</Button>
          <Button disabled={conflict || !Object.keys(changes).length} onClick={() => annotate(changes)}>{t('common.save')}</Button>
        </div>
      </fieldset>}
      <section className="flex flex-wrap gap-2">
        {item.status === 'active' && <Button size="sm" disabled={disabled} variant="outline" onClick={() => apply({action:completed ? 'reopen' : 'complete'})}>
          {t(completed ? 'timeline.curate.reopen' : 'timeline.curate.complete')}
        </Button>}
        <Button size="sm" disabled={disabled} variant="outline" onClick={() => apply({action:item.status === 'hidden' ? 'unhide' : 'hide'})}>
          {t(item.status === 'hidden' ? 'timeline.curate.unhide' : 'timeline.curate.hide')}
        </Button>
        {item.status === 'active' && <Button size="sm" disabled={disabled} variant="ghost"  className="text-destructive" onClick={() => setConfirm(true)}>{t('timeline.curate.delete')}</Button>}
      </section>
      {confirm && <div role="alert" className="space-y-3 rounded-lg border border-destructive/40 p-4 text-sm">
        <p>{t('timeline.curate.deleteHint',{title,count:item.source_event_count})}</p>
        <Button size="sm" variant="ghost" onClick={() => setConfirm(false)}>{t('common.cancel')}</Button>
        <Button size="sm" disabled={disabled} variant="destructive" onClick={() => apply({action:'delete', confirmed:true})}>{t('timeline.curate.confirmDelete')}</Button>
      </div>}
      <Members key={item.structure_revision} item={item} apply={apply} disabled={busy || !!editing}
        chapterEdits={chapters?.rows} onEditChapters={editChapters} conflict={conflict}/>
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
