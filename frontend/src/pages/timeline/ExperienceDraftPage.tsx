import { useCallback, useEffect, useRef, useState } from 'react';
import { useParams } from 'react-router';
import { useTranslation } from 'react-i18next';
import { experienceApi, type Draft, type DraftEdits } from '@/api/modules/timelineExperiences';
import { useAppNavigate } from '@/hooks/useAppNavigate';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { CoverControls, EvidenceLine, PageFooter, ReturnLink, titleOf } from '@/components/timeline/experiences/Common';
import { experiencePath, useTimelineState } from '@/components/timeline/experiences/navigation';
import { usePages } from '@/components/timeline/experiences/usePages';
import { writeError } from '@/components/timeline/experiences/useStartDraft';
import { SourceIconProvider } from '@/components/timeline/immersive/SourceIconProvider';
import { ProtectedImage } from '@/components/media/ProtectedImage';
import { resolveTimelineAssetUrl } from '@/utils/timelineAssetUrl';

export default function ExperienceDraftPage() {
  const {id} = useParams();
  return id ? <SourceIconProvider><DraftEditor key={id} id={id}/></SourceIconProvider> : null;
}

interface Session {
  server: Draft;
  pending: DraftEdits;
  queue: Promise<void>;
  timer?: number;
  error?: ReturnType<typeof writeError>;
  writing: number;
  closing: boolean;
}

function DraftEditor({id}: {id: string}) {
  const { t } = useTranslation('app');
  const {calendar} = useTimelineState();
  const navigate = useAppNavigate();
  const begin = useRequestOwner(id);
  const [draft, setDraft] = useState<Draft>();
  const [error, setError] = useState<ReturnType<typeof writeError>>();
  const [saving, setSaving] = useState(false);
  const [closing, setClosing] = useState(false);
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const session = useRef<Session>();
  const reset = useCallback(() => {
    begin('read');
    window.clearTimeout(session.current?.timer);
    session.current = undefined;
    setDraft(undefined); setClosing(false); setSaving(false); setConfirmDiscard(false);
  }, [begin]);
  const load = useCallback(async (silent = false) => {
    if (silent && session.current && (session.current.writing || session.current.closing)) return;
    const current = begin('read');
    if (!silent) setError(undefined);
    try {
      const item = await experienceApi.draft(id);
      if (!current()) return;
      const previous = session.current;
      if (silent && previous && (previous.error || Object.keys(previous.pending).length)) {
        if (item.revision !== previous.server.revision) {
          previous.error = 'conflict';
          setError('conflict');
        }
        return;
      }
      session.current = { server: item, pending: {}, queue: Promise.resolve(), writing: 0, closing: false };
      setDraft(item); setError(undefined); setSaving(false);
    } catch (err) {
      if (!current()) return;
      reset(); setError(writeError(err));
    }
  }, [begin, id, reset]);
  useEffect(() => {void load(); return () => {
    window.clearTimeout(session.current?.timer); session.current = undefined;
  };}, [load]);
  useCenterRefresh(() => load(true), ['memory', 'timeline', 'sources', 'chat']);
  useTimelineInvalidation(reset);

  // A write takes the latest queued edits only when the previous revision has been acknowledged.
  const flush = (owner: Session, file?: File) => {
    window.clearTimeout(owner.timer);
    begin('read');
    owner.writing++;
    setSaving(true);
    owner.queue = owner.queue.then(async () => {
      if (owner !== session.current || owner.error) return;
      const changes = owner.pending;
      owner.pending = {};
      try {
        if (Object.keys(changes).length) {
          owner.server = await experienceApi.editDraft(owner.server, changes, crypto.randomUUID());
        }
        if (file && owner === session.current) owner.server = await experienceApi.draftCover(owner.server, file);
        if (owner === session.current) {
          setDraft({...owner.server, ...owner.pending});
          setError(undefined);
        }
      } catch (err) {
        if (owner !== session.current) return;
        owner.error = writeError(err);
        if (owner.error === 'unavailable') reset();
        else owner.pending = {...changes, ...owner.pending};
        setError(owner.error);
      }
    }).finally(() => {
      owner.writing--;
      if (owner === session.current && !owner.writing && !owner.timer) setSaving(false);
    });
    owner.timer = undefined;
    return owner.queue;
  };
  const change = (changes: DraftEdits) => {
    const owner = session.current;
    if (!owner || owner.closing || !draft) return;
    begin('read');
    setDraft({...draft, ...changes});
    owner.pending = {...owner.pending, ...changes};
    window.clearTimeout(owner.timer);
    if (owner.error) return;
    owner.timer = window.setTimeout(() => {void flush(owner);}, 350);
    setSaving(true);
  };
  const finish = async (operation: 'commit' | 'save' | 'discard') => {
    const owner = session.current;
    if (!owner || owner.closing || owner.error) return;
    owner.closing = true;
    setClosing(true);
    try {
      await flush(owner);
      if (session.current !== owner || owner.error) return;
      if (operation === 'discard') await experienceApi.discard(owner.server);
      if (operation === 'commit') {
        const item = await experienceApi.commit(owner.server, `commit-${id}-${owner.server.revision}`);
        if (session.current !== owner) return;
        if (!calendar) {
          navigate(experiencePath(item.experience_id), {replace: true});
          return;
        }
      }
      if (session.current === owner) navigate(calendar ? '/timeline' : '/timeline/experiences', {replace: true, state: {calendar}});
    } catch (err) {
      if (owner === session.current) {
        owner.error = writeError(err);
        if (owner.error === 'unavailable') reset();
        setError(owner.error);
      }
    } finally {
      owner.closing = false;
      if (session.current === owner) setClosing(false);
    }
  };
  const retry = () => {
    const owner = session.current;
    if (error === 'failed' && owner) {
      owner.error = undefined;
      setError(undefined);
      void flush(owner);
    } else void load();
  };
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
        <Button variant="outline" className="mt-2" disabled={closing || saving} onClick={retry}>{t(error === 'conflict' ? 'timeline.curate.reload' : 'timeline.review.retry')}</Button>
      </div>}
      {!draft && !error && <p role="status">{t('common.loading')}</p>}
      {draft && <fieldset disabled={closing || !!error} className="min-w-0 space-y-6">
        <Target value={draft.target_experience_id ?? ''} onChange={value => change({target_experience_id: value || null})}/>
        {draft.target_experience_id ? <p className="text-sm text-muted-foreground">{t('timeline.curate.addHint')}</p> : <>
          <label className="block space-y-2 text-sm">{t('timeline.curate.name')}
            <Input value={draft.title} className="mt-2" onChange={e => change({title: e.target.value})}/>
          </label>
          <label className="block text-sm">{t('timeline.curate.note')}
            <Textarea value={draft.user_note} className="mt-2" onChange={e => change({user_note: e.target.value})}/>
          </label>
          <div className="flex flex-wrap items-center gap-2">
            {url && <ProtectedImage className="h-16 w-24 rounded-md object-cover" src={url} alt=""/>}
            <CoverControls hasCover={!!url} disabled={closing} clear={() => change({clear_cover: true})}
              upload={file => {if (session.current) void flush(session.current, file);}}/>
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
            <Button variant="outline" onClick={() => void finish('save')}>{t('timeline.curate.saveDraft')}</Button>
            <Button disabled={!selected.size}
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
