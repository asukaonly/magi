import { useRef, useState } from 'react';
import { TimelineMediaSuspended } from '@/components/media/timelineMediaAccess';
import { Ellipsis, NotebookPen } from 'lucide-react';
import { DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator } from '@/components/ui/dropdown-menu';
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
import { Suggestions } from '@/components/timeline/experiences/Suggestions';
import { ExperienceReading } from './ExperienceReading';
import { ExperienceReader } from '@/components/timeline/experiences/reading';
import { PhotoSettings } from '@/components/timeline/experiences/photos/PhotoSettings';
import { useExperiencePhotos } from '@/components/timeline/experiences/photos/useExperiencePhotos';
import { useExperienceEditor } from './useExperienceEditor';
import { Members } from './Members';

export default function ExperienceDetailPage() {
  const {id} = useParams();
  const {hidden} = useTimelineState();
  return id ? <SourceIconProvider><Detail key={id + String(hidden)} id={id} hidden={hidden === true}/></SourceIconProvider> : null;
}

function Detail({id, hidden}: {id: string; hidden: boolean}) {
  const {t} = useTranslation('app');
  const {calendar, eventId} = useTimelineState();
  const [organizing, setOrganizing] = useState(false);
  const [compact, setCompact] = useState(false);
  const scroll = useRef<HTMLElement>(null);
  const top = () => {
    if (scroll.current) scroll.current.scrollTop = 0;
    setCompact(false);
  };
  const {
    item, editing, chapters, editAnnotation, editChapters, busy, loading, error, conflict,
    chapterConflict, confirm, setConfirm, mediaPending, write, retry, reload, cancel, continueEditing,
  } = useExperienceEditor(id, hidden);
  const photos = useExperiencePhotos(item, mediaPending);
  if (!item) return <main className="mx-auto max-w-[860px] space-y-5 p-6"><ReturnLink/>
    {loading ? <p role="status">{t('common.loading')}</p> : <p role="alert">{t(`timeline.curate.${error === 'editInterrupted' ? 'failed' : error ?? 'unavailable'}`)}
      <Button variant="ghost" size="sm" onClick={retry}>{t('timeline.review.retry')}</Button></p>}
  </main>;
  const apply = (change: ExperienceAction) => {
    const key = crypto.randomUUID();
    void write(async () => {
      await experienceApi.apply(item, change, key);
      if (change.action === 'delete') photos.forget(item.experience_id);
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
  const disabled = busy || !!editing || !!chapters;
  const changes: Annotations = {};
  if (editing?.title !== undefined && editing.title !== (item.user_label ?? '')) changes.user_label = editing.title;
  if (editing?.note !== undefined && editing.note !== (item.user_note ?? '')) changes.user_note = editing.note;
  const completed = item.progress === 'completed';
  const showReviewFirst = !organizing && !item.review_rejected && !!item.experience_review;
  const hasReviewControls = organizing || item.review_preview || item.review_status === 'queued' || item.review_status === 'failed';
  const reviewPanel = item.status === 'active' && (showReviewFirst || hasReviewControls) &&
    <Review key={item.version} item={item} disabled={disabled || confirm} onAction={review}/>;
  return <TimelineMediaSuspended.Provider value={photos.suspended}><main ref={scroll} tabIndex={-1} data-photo-reader className="memory-theme-surface h-full overflow-y-auto"
    onScroll={event => setCompact(event.currentTarget.scrollTop > 96)}>
    <ExperienceReader className="space-y-5 px-5 pt-2 pb-6 sm:px-8">
      <div className="sticky top-0 z-10 -mx-2 flex flex-wrap items-center justify-between gap-2 bg-background px-2 py-2">
        <ReturnLink/>
        {compact && <span aria-hidden className="hidden min-w-0 flex-1 truncate text-center text-sm font-medium sm:block">{title}</span>}
        {item.status === 'active' ? <div className="flex items-center gap-1">
          {!disabled && !confirm && <PhotoSettings item={item} photos={photos}/>}
          <Button size="sm" variant={organizing ? 'secondary' : 'outline'} disabled={disabled || confirm}
            aria-pressed={organizing} onClick={() => {top(); setOrganizing(value => !value);}}>
            <NotebookPen size={15}/>{t(organizing ? 'timeline.readExperience.read' : 'timeline.readExperience.organize')}
          </Button>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button size="sm" variant="ghost" aria-label={t('timeline.readExperience.settings')} disabled={disabled || confirm}>
                <Ellipsis size={18}/>
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onSelect={() => annotate({user_pinned: !item.user_pinned})}>
                {t(item.user_pinned ? 'timeline.curate.unpin' : 'timeline.curate.pin')}
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => apply({action:completed ? 'reopen' : 'complete'})}>
                {t(completed ? 'timeline.curate.reopen' : 'timeline.curate.complete')}
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => apply({action:'hide'})}>{t('timeline.curate.hide')}</DropdownMenuItem>
              <DropdownMenuSeparator/>
              <DropdownMenuItem destructive onSelect={() => {top(); setConfirm(true);}}>{t('timeline.curate.delete')}</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div> : <Button size="sm" disabled={disabled} variant="outline" onClick={() => apply({action:'unhide'})}>
          {t('timeline.curate.unhide')}
        </Button>}
      </div>
      <ExperienceHero item={item} photos={photos}/>
      {showReviewFirst && reviewPanel}
      {organizing && item.status === 'active' && <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="outline" disabled={disabled || confirm} onClick={() => editAnnotation({})}>{t('timeline.curate.edit')}</Button>
        <CoverControls disabled={disabled || confirm} hasCover={!!item.user_cover_asset_ref} clear={() => annotate({clear_cover:true})}
          upload={file => void write(async () => {
            const next = await experienceApi.upload(item, file);
            photos.select(item, 'cover');
            return next;
          })}/>
      </div>}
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
      {confirm && <div role="alert" className="space-y-3 rounded-lg border border-destructive/40 p-4 text-sm">
        <p>{t('timeline.curate.deleteHint',{title,count:item.source_event_count})}</p>
        <Button size="sm" variant="ghost" onClick={() => setConfirm(false)}>{t('common.cancel')}</Button>
        <Button size="sm" disabled={disabled} variant="destructive" onClick={() => apply({action:'delete', confirmed:true})}>{t('timeline.curate.confirmDelete')}</Button>
      </div>}
      {organizing && item.status === 'active'
        ? <Members key={item.structure_revision} item={item} apply={apply} disabled={busy || !!editing || confirm}
          chapterEdits={chapters?.rows} onEditChapters={editChapters} conflict={conflict}/>
        : <ExperienceReading key={JSON.stringify([item.version, eventId])} item={item} photos={photos}/>}
      {item.status === 'active' && !completed && !organizing && !busy && !confirm &&
        <Suggestions targetExperienceId={id} calendar={calendar}/>}
      {!showReviewFirst && reviewPanel}
    </ExperienceReader>
  </main></TimelineMediaSuspended.Provider>;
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
    <h2 className="text-xs text-muted-foreground">{t('timeline.curate.system')}</h2>
    {explanation && <p className="whitespace-pre-wrap text-sm leading-7 wrap-anywhere">{explanation}</p>}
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
