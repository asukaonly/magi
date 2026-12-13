import { useEffect, useState } from 'react';
import { useParams } from 'react-router';
import { useTranslation } from 'react-i18next';
import { experienceApi } from '@/api/modules/timelineExperiences';
import { useDraftEditor } from './useDraftEditor';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { CoverControls, EvidenceLine, PageFooter, ReturnLink, titleOf } from '@/components/timeline/experiences/Common';
import { usePages } from '@/components/timeline/experiences/usePages';
import { SourceIconProvider } from '@/components/timeline/immersive/SourceIconProvider';
import { ProtectedImage } from '@/components/media/ProtectedImage';
import { resolveTimelineAssetUrl } from '@/utils/timelineAssetUrl';

export default function ExperienceDraftPage() {
  const {id} = useParams();
  return id ? <SourceIconProvider><DraftEditor key={id} id={id}/></SourceIconProvider> : null;
}

function DraftEditor({id}: {id: string}) {
  const { t } = useTranslation('app');
  const {manualBlocked, draft, error, saving, closing, confirmDiscard, setConfirmDiscard, retry, change, finish, upload, manual, recover} = useDraftEditor(id);
  const canReview = !manualBlocked && draft && (draft.suggestion || draft.target_changed) && error !== 'failed';
  const url = resolveTimelineAssetUrl(draft?.user_cover_asset_ref);
  const selected = new Set(draft?.event_ids);
  return <main className="memory-theme-surface h-full overflow-y-auto">
    <div className="mx-auto w-full max-w-[860px] space-y-5 px-5 py-5 sm:px-8">
      <div className="flex flex-wrap items-center justify-between gap-2">
        {draft && (saving || error || closing)
          ? <span role="status" className="py-2 text-xs text-muted-foreground">{saving && !error ? t('common.saving') : ''}</span>
          : <ReturnLink/>}
        <h1 className="text-lg font-semibold">{t('timeline.curate.draft')}</h1>
      </div>
      {error && <div role="alert" className="rounded-md border p-4 text-sm">
        <p>{t(`timeline.curate.${error}`)}</p>
        {recover && <Button className="mt-2 mr-2" disabled={closing || saving} onClick={recover}>{t('timeline.curate.continueEditing')}</Button>}
        <Button variant="outline" className="mt-2" disabled={closing || saving} onClick={retry}>{t(error === 'conflict' || error === 'invalid' ? 'timeline.curate.reload' : 'timeline.review.retry')}</Button>
      </div>}
      {!draft && !error && <p role="status">{t('common.loading')}</p>}
      {canReview && <div className="space-y-2 rounded-md border p-4 text-sm">
        <p>{t(draft.target_changed ? 'timeline.curate.targetChanged' : 'timeline.curate.manualHint')}</p>
        <Button variant="outline" size="sm" disabled={closing || saving} onClick={manual}>{t('timeline.curate.makeManual')}</Button>
      </div>}
      {draft && <fieldset disabled={closing || (!!error && error !== 'invalid')} className="min-w-0 space-y-6">
        <Target value={draft.target_experience_id ?? ''} onChange={value => change({target_experience_id: value || null})}/>
        {draft.target_experience_id ? <p className="text-sm text-muted-foreground">{t('timeline.curate.addHint')}</p> : <>
          <label className="block space-y-2 text-sm">{t('timeline.curate.name')}
            <Input maxLength={200} value={draft.title} className="mt-2" onChange={e => change({title: e.target.value})}/>
          </label>
          <label className="block text-sm">{t('timeline.curate.note')}
            <Textarea maxLength={10000} value={draft.user_note} className="mt-2" onChange={e => change({user_note: e.target.value})}/>
          </label>
          <div className="flex flex-wrap items-center gap-2">
            {url && <ProtectedImage className="h-16 w-24 rounded-md object-cover" src={url} alt=""/>}
            <CoverControls hasCover={!!url} disabled={closing} clear={() => change({clear_cover: true})}
              upload={upload}/>
          </div>
        </>}
        <section>
          <h2 className="border-b pb-3 font-semibold">{t('timeline.curate.selected', {count: selected.size})}</h2>
          {[true, false].map(included => {
            const records = draft.evidence.filter(item => selected.has(item.event_id) === included);
            return records.length > 0 && <div key={String(included)} className="divide-y">
              {!included && <h3 className="pb-2 pt-4 text-sm font-medium text-muted-foreground">{t('timeline.curate.excluded')}</h3>}
              {records.map(record => <EvidenceLine key={record.event_id} item={record} selected={included}
                disableToggle={included && selected.size === 1} toggle={() => change({event_ids: included ? draft.event_ids.filter(key => key !== record.event_id) : [...draft.event_ids, record.event_id]})}/>)}
            </div>;
          })}
        </section>
        <footer className="sticky bottom-0 flex flex-wrap items-center justify-end gap-2 border-t bg-background/95 py-4">
          {confirmDiscard ? <>
            <span className="mr-auto text-sm">{t('timeline.curate.discardHint')}</span>
            <Button variant="ghost" onClick={() => setConfirmDiscard(false)}>{t('common.cancel')}</Button>
            <Button variant="destructive" onClick={() => void finish('discard')}>{t('timeline.curate.discard')}</Button>
          </> : <>
            <Button variant="ghost" className="mr-auto" onClick={() => setConfirmDiscard(true)}>{t('timeline.curate.discard')}</Button>
            <Button variant="outline" disabled={!!error} onClick={() => void finish('save')}>{t('timeline.curate.saveDraft')}</Button>
            <Button disabled={!selected.size || draft.target_changed || !!error}
              onClick={() => void finish('commit')}>{t(draft.target_experience_id ? 'timeline.curate.add' : 'timeline.curate.create')}</Button>
          </>}
        </footer>
      </fieldset>}
    </div>
  </main>;
}

function Target({value, onChange}: {value: string; onChange: (value: string) => void}) {
  const {t} = useTranslation('app');
  const page = usePages('target', cursor => experienceApi.list('ongoing', cursor));
  const [target, setTarget] = useState('');
  const missing = value && !page.items.some(item => item.experience_id === value);
  useEffect(() => {
    let active = true;
    setTarget('');
    if (missing) void experienceApi.get(value, false).then(
      item => {if (active) setTarget(titleOf(item, t('timeline.curate.untitled')));},
      () => {if (active) setTarget(t('timeline.curate.unavailable'));},
    );
    return () => {active = false;};
  }, [missing, value, t]);
  return <section className="flex flex-wrap items-center gap-2">
    <label className="flex min-w-0 flex-1 flex-col gap-2 text-sm">{t('timeline.curate.target')}
      <select className="h-10 rounded-md border bg-background px-3" value={value} onChange={e => onChange(e.target.value)}>
        <option value="">{t('timeline.curate.create')}</option>
        {missing && <option value={value}>{target || t('common.loading')}</option>}
        {page.items.map(item => <option key={item.experience_id} value={item.experience_id}>{titleOf(item, t('timeline.curate.untitled'))}</option>)}
      </select>
    </label>
    <PageFooter page={page}/>
  </section>;
}
