import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { Link } from 'react-router';
import { useTranslation } from 'react-i18next';
import { ChevronRight, Pin, Search, Settings2, NotebookPen } from 'lucide-react';
import { toast } from 'sonner';
import { experienceApi, type Evidence, type DraftSummary, type Organization, type ExperienceFilter } from '@/api/modules/timelineExperiences';
import { Button } from '@/components/ui/button';
import { ProtectedImage } from '@/components/media/ProtectedImage';
import { Input } from '@/components/ui/input';
import { searchClues } from '@/components/timeline/searchClues';
import { HistoryReader, localDateBounds, type HistorySearch } from '@/components/timeline/HistoryReader';
import { PageFooter, titleOf } from '@/components/timeline/experiences/Common';
import { RecordCaption } from '@/components/timeline/RecordCaption';
import { Suggestions } from '@/components/timeline/experiences/Suggestions';
import { usePages } from '@/components/timeline/experiences/usePages';
import { useStartDraft } from '@/components/timeline/experiences/useStartDraft';
import { draftPath, experiencePath, useTimelineState } from '@/components/timeline/experiences/navigation';
import { SourceIconProvider } from '@/components/timeline/immersive/SourceIconProvider';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { getRuntimeConfig } from '@/runtime/config';
import { experienceDates } from '@/components/timeline/experiences/dates';
import { SourceIcon, observationLabel } from '@/components/timeline/immersive/SourceIcon';
import { resolveTimelineAssetUrl } from '@/utils/timelineAssetUrl';
import { useChatShellStore, type TimelinePanelState } from '@/stores/chat-shell';
import { cn } from '@/lib/utils';

const views = {
  library: ['all', 'ongoing', 'completed'],
  organize: ['suggestions', 'drafts'],
  manage: ['hidden', 'dismissed'],
} as const;
type View = keyof typeof views;
type Filter = (typeof views)[View][number];

type Shelf = TimelinePanelState['shelf'];

// Only the filter and geometry survive navigation. Rebuild pages with fresh cursors.
function useShelfPosition(filter: ExperienceFilter | 'drafts', depth: number, resume: Shelf) {
  const list = useRef<HTMLDivElement>(null);
  const restored = useRef(false);
  useLayoutEffect(() => {
    const main = list.current?.closest('main');
    if (!main || filter === 'hidden' || !depth) return;
    if (!restored.current) {
      main.scrollTop = resume?.filter === filter ? resume.top : 0;
      restored.current = true;
    }
    const { setTimelinePanel } = useChatShellStore.getState();
    const shelf = { filter, depth, top: main.scrollTop };
    setTimelinePanel({ shelf });
    return () => {
      if (useChatShellStore.getState().timelinePanel.shelf === shelf) {
        setTimelinePanel({ shelf: { ...shelf, top: main.scrollTop } });
      }
    };
  }, [depth, filter, resume]);
  return list;
}

export default function ExperiencesPage() {
  const {t} = useTranslation('app');
  const {hidden, settings: openSettings} = useTimelineState();
  const [resume, setResume] = useState(() => hidden || openSettings ? undefined : useChatShellStore.getState().timelinePanel.shelf);
  const [filter, select] = useState<Filter | 'settings'>(hidden ? 'hidden' : openSettings ? 'settings' : resume?.filter ?? 'all');
  const setFilter = (next: Filter | 'settings') => {
    if (next === filter) return;
    setResume(undefined);
    select(next);
  };
  const [finding, setFinding] = useState<HistorySearch | 'empty'>();
  const view: View = filter === 'drafts' || filter === 'suggestions' ? 'organize'
    : filter === 'hidden' || filter === 'dismissed' || filter === 'settings' ? 'manage' : 'library';
  const draft = useStartDraft(filter);
  const [draftDepth] = useState(() => resume?.filter === 'drafts' ? resume.depth : 1);
  const drafts = usePages('drafts', experienceApi.drafts, draftDepth);
  const controls = (
      <div className="flex flex-wrap gap-1" role="group" aria-label={t('timeline.curate.filter')}>
        {view !== 'library' && <Button size="sm" variant="ghost" onClick={() => setFilter('all')}>{t('timeline.curate.back')}</Button>}
        {view === 'manage' && <Button size="sm" variant={filter === 'settings' ? 'secondary' : 'ghost'}
          aria-pressed={filter === 'settings'} onClick={() => setFilter('settings')}>{t('timeline.readExperience.settings')}</Button>}
        {views[view].map(name => <button type="button" key={name} aria-pressed={filter === name} onClick={() => setFilter(name)}
          className={cn('whitespace-nowrap rounded-md px-3 py-1.5 text-sm hover:bg-muted', filter === name ? 'bg-muted font-medium' : 'text-muted-foreground')}>
          {t(`timeline.curate.filters.${name}`)}
        </button>)}
      </div>
  );
  return <SourceIconProvider><main className="memory-theme-surface h-full overflow-y-auto">
    <div className="mx-auto w-full max-w-[960px] space-y-6 px-5 py-7 sm:px-8">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">{t('timeline.curate.title')}</h1>
        <div className="flex flex-wrap items-center gap-1">
          <Button size="sm" variant="ghost" onClick={() => setFinding('empty')}><Search size={15}/>{t('timeline.find.search')}</Button>
          {view === 'library' && drafts.items.length > 0 &&
            <Button size="sm" variant="outline" onClick={() => setFilter('drafts')}>
              {t('timeline.curate.filters.drafts')} · {drafts.items.length}{drafts.more && '+'}
            </Button>}
          <Button size="sm" variant={view === 'organize' ? 'secondary' : 'outline'}
            aria-expanded={view === 'organize'} onClick={() => setFilter(view === 'organize' ? 'all' : 'suggestions')}>
            <NotebookPen size={15}/>{t('timeline.readExperience.organize')}
          </Button>
          <Button size="sm" variant={view === 'manage' ? 'secondary' : 'ghost'}
            aria-expanded={view === 'manage'} aria-label={t('timeline.curate.settings')}
            title={t('timeline.readExperience.settings')} onClick={() => setFilter(view === 'manage' ? 'all' : 'settings')}>
            <Settings2 size={16}/>
          </Button>
        </div>
      </header>
      {view !== 'library' && controls}
      {filter === 'suggestions' && <Description draft={draft} find={setFinding}/>}
      {filter === 'settings' ? <Settings/> : filter === 'drafts' ? <Drafts page={drafts} resume={resume}/> : filter === 'suggestions' || filter === 'dismissed'
        ? <Suggestions key={filter} dismissed={filter === 'dismissed'}/> : <Experiences key={filter} filter={filter} resume={resume}
            controls={view === 'library' && controls} find={() => setFinding('empty')}/>}
    </div>
    {finding && <HistoryReader initialSearch={finding === 'empty' ? undefined : finding} onClose={() => setFinding(undefined)} busy={draft.busy} onChoose={ids => void draft.start({event_ids: ids})}/>}
  </main></SourceIconProvider>;
}

function Description({draft, find}: {draft: ReturnType<typeof useStartDraft>; find: (request: HistorySearch) => void}) {
  const {t, i18n} = useTranslation('app');
  const [text, setText] = useState('');
  const [from, setFrom] = useState('');
  const [until, setUntil] = useState('');
  useTimelineInvalidation(() => {setText(''); setFrom(''); setUntil('');});
  const bounds = localDateBounds(from, until);
  const terms = draft.failure === 'noMatch' ? searchClues(text.trim(), i18n.language) : [];
  return <details className="text-sm">
    <summary className="cursor-pointer text-muted-foreground hover:text-foreground">{t('timeline.curate.describe')}</summary>
    <form className="mt-3 flex flex-wrap items-end gap-3" onSubmit={event => {
      event.preventDefault();
      if (!text.trim()) return find({query:'', ...bounds});
      const {start, end} = bounds;
      void draft.start({query_text: text.trim(), time_start: start, time_end: end});
    }}>
      <Input className="min-w-48 flex-1" aria-label={t('timeline.curate.description')} placeholder={t('timeline.curate.description')}
        disabled={draft.busy} maxLength={256} value={text} onChange={event => {draft.clearFailure(); setText(event.target.value);}}/>
      <label className="space-y-1 text-xs">{t('timeline.find.from')}
        <Input type="date" value={from} max={until} disabled={draft.busy} onChange={event => {draft.clearFailure(); setFrom(event.target.value);}}/>
      </label>
      <label className="space-y-1 text-xs">{t('timeline.find.until')}
        <Input type="date" value={until} min={from} disabled={draft.busy} onChange={event => {draft.clearFailure(); setUntil(event.target.value);}}/>
      </label>
      <Button type="submit" disabled={(!text.trim() && !from && !until) || draft.busy}>
        {t(text.trim() ? 'timeline.curate.startDraft' : 'timeline.find.search')}
      </Button>
    </form>
    {draft.failure && <div className="mt-3 space-y-2">
      <p role="alert">{t(`timeline.curate.queryError.${draft.failure}`)}</p>
      <div className="flex flex-wrap items-center gap-2">
        {terms.length > 0 && <span className="text-muted-foreground">{t('timeline.find.tryClues')}</span>}
        {terms.map(term => <Button key={term} size="sm" variant="outline" onClick={() => find({query:term,...bounds})}>{term}</Button>)}
        <Button variant="ghost" size="sm" onClick={() => find({query:text.trim(),...bounds})}>{t('timeline.curate.pickInstead')}</Button>
      </div>
    </div>}
  </details>;
}

function Settings() {
  const {t, i18n} = useTranslation('app');
  const [data, setData] = useState<Organization>();
  const readOnly = getRuntimeConfig().mode === 'remote';
  const [busy, setBusy] = useState(false);
  const begin = useRequestOwner();
  const update = useCallback(async (changes?: Parameters<typeof experienceApi.organization>[0]) => {
    const current = begin('settings');
    setBusy(true);
    try {
      const next = await experienceApi.organization(changes);
      if (current()) setData(next);
    } catch { if (current()) toast.error(t('timeline.curate.failed')); }
    finally { if (current()) setBusy(false); }
  }, [begin, t]);
  useEffect(() => {void update();}, [update]);
  useEffect(() => {
    if (data?.status !== 'running') return;
    const timer = window.setTimeout(() => void update(), 3000);
    return () => window.clearTimeout(timer);
  }, [data, update]);
  return <fieldset disabled={busy || (!!data && readOnly)} className="flex flex-wrap items-center gap-4 rounded-lg border p-4 text-sm">
    {data && <>
      {readOnly && <p className="w-full text-muted-foreground">{t('timeline.curate.localOnly')}</p>}
      <label className="flex items-center gap-2"><input type="checkbox" checked={data.enabled} onChange={e => void update({enabled: e.target.checked})}/>{t('timeline.curate.discover')}</label>
      <label className="flex items-center gap-2"><input type="checkbox" disabled={!data.enabled} checked={data.model_enabled} onChange={e => void update({model_enabled: e.target.checked})}/>{t('timeline.curate.enhance')}</label>
      <span className="text-xs text-muted-foreground">{t(`timeline.curate.status.${data.status}`)} {data.updated_at ? new Date(data.updated_at * 1000).toLocaleString(i18n.language) : ''}</span>
    </>}
    <Button size="sm" variant="outline" disabled={data?.status === 'running' || data?.status === 'disabled'} onClick={() => void update(data ? {refresh:true} : undefined)}>
      {t(data ? 'timeline.curate.refresh' : 'timeline.review.retry')}
    </Button>
  </fieldset>;
}

function Experiences({filter, controls, find, resume}: {
  filter: ExperienceFilter; resume: Shelf; controls: ReactNode; find: () => void;
}) {
  const {t} = useTranslation('app');
  const page = usePages(filter, cursor => experienceApi.list(filter, cursor), resume?.depth);
  const list = useShelfPosition(filter, page.depth, resume);
  const empty = !page.loading && !page.failed && !page.more && !page.items.length;
  if (empty && filter === 'all') return <div ref={list}>
    <p className="mb-4 max-w-prose text-sm leading-6 text-muted-foreground">{t('timeline.readExperience.emptyLibrary')}</p>
    <Button onClick={find}><Search size={16}/>{t('timeline.readExperience.firstSearch')}</Button>
    <Suggestions preview/>
  </div>;
  return <>{(filter !== 'all' || page.depth > 0 || page.failed) && controls}<div ref={list} className="divide-y border-t">
    {page.items.map(item => <Row key={item.experience_id} to={experiencePath(item.experience_id)} hidden={filter === 'hidden'}
      title={titleOf(item, t('timeline.curate.untitled'))} pinned={item.user_pinned} note={item.user_note}
      cover={item.user_cover_asset_ref} start={item.time_start} end={item.time_end}
      chapters={item.chapter_titles} latest={item.latest_evidence} titleStatus={item.title_correction_status}
      meta={t(`timeline.curate.filters.${item.progress}`) + ' · ' + t('timeline.review.records', {count: item.source_event_count})}/>)}
    {empty && <p className="py-8 text-sm leading-6 text-muted-foreground">{t('timeline.readExperience.emptyFilter')}</p>}
    <PageFooter page={page}/>
  </div></>;
}

function Drafts({page, resume}: {page: ReturnType<typeof usePages<DraftSummary>>; resume: Shelf}) {
  const list = useShelfPosition('drafts', page.depth, resume);
  const {t} = useTranslation('app');
  return <div ref={list} className="divide-y border-t">
    {page.items.map(item => <Row key={item.draft_id} to={draftPath(item.draft_id)} title={item.title || item.display_title || t('timeline.curate.untitled')}
      titleStatus={item.title_correction_status} meta={t('timeline.readExperience.toAdd', {count:item.source_event_count})}
      cover={item.user_cover_asset_ref} start={item.time_start} end={item.time_end}/>)}
    {!page.loading && !page.failed && !page.more && !page.items.length && <p className="py-8 text-sm text-muted-foreground">{t('timeline.curate.noDrafts')}</p>}
    <PageFooter page={page}/>
  </div>;
}

function Row({to, title, titleStatus, pinned, note, cover, start, end, meta, hidden, chapters, latest}: {
  to: string; title: string; titleStatus: DraftSummary['title_correction_status']; pinned?: boolean; note?: string | null; cover?: string | null;
  start: number; end: number; meta?: string; hidden?: boolean; chapters?: string[]; latest?: Evidence;
}) {
  const {i18n, t} = useTranslation('app');
  const url = resolveTimelineAssetUrl(cover);
  const recent = latest && latest.content_preview !== title && latest.compact_title !== title ? latest : null;
  return <Link to={to} state={{hidden}} className="flex items-center gap-3 rounded-md px-2 py-6 hover:bg-muted/40 focus-visible:ring-2 sm:gap-5">
    {url && <ProtectedImage src={url} className="h-20 w-20 shrink-0 rounded-md object-cover sm:h-28 sm:w-36" alt=""/>}
    <div className="min-w-0 flex-1">
      <div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
        <time>{experienceDates(start, end, i18n.language)}</time>{meta}
        {titleStatus !== 'uncorrected' && <span>{t(`timeline.find.${titleStatus}`)}</span>}
      </div>
      <h2 className="mt-2 text-xl font-medium wrap-anywhere">{pinned && <Pin className="mr-2 inline text-primary" size={15}/>}{title}</h2>
      {note && <blockquote aria-label={t('timeline.curate.note')} className="mt-2 line-clamp-2 border-l-2 border-primary/35 pl-3 text-sm leading-6 wrap-anywhere">{note}</blockquote>}
      {chapters && chapters.length > 0 && <p className="mt-3 line-clamp-2 text-sm leading-6 text-primary wrap-anywhere">
        {chapters.join('  →  ')}
      </p>}
      {recent && <div className="mt-3 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-muted-foreground">
        <span className="text-xs">{t('timeline.readExperience.latest', {
          date: experienceDates(recent.timestamp, recent.timestamp, i18n.language),
        })}</span>
        <span className="inline-flex min-w-0 items-center gap-2">
          <SourceIcon sourceType={recent.source} className="h-3.5 w-3.5 shrink-0"/>
          <span className="sr-only">{observationLabel(recent.source, recent.timestamp, t)}</span>
          <span className="line-clamp-1 wrap-anywhere">
            <RecordCaption title={recent.content_preview} compact={recent.compact_title}/>
          </span>
        </span>
        {recent.correction_status && recent.correction_status !== 'uncorrected' && recent.correction_status !== titleStatus &&
          <span className="text-xs">{t(`timeline.find.${recent.correction_status}`)}</span>}
      </div>}
    </div>
    <ChevronRight className="shrink-0 text-muted-foreground" size={16}/>
  </Link>;
}
