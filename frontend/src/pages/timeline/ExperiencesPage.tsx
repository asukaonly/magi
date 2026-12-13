import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router';
import { useTranslation } from 'react-i18next';
import { ChevronRight, Pin, Search, Settings2 } from 'lucide-react';
import { toast } from 'sonner';
import { experienceApi, type Organization, type ExperienceFilter } from '@/api/modules/timelineExperiences';
import { Button } from '@/components/ui/button';
import { ProtectedImage } from '@/components/media/ProtectedImage';
import { Input } from '@/components/ui/input';
import { HistoryReader, localDateBounds } from '@/components/timeline/HistoryReader';
import { PageFooter, titleOf } from '@/components/timeline/experiences/Common';
import { Suggestions } from '@/components/timeline/experiences/Suggestions';
import { usePages } from '@/components/timeline/experiences/usePages';
import { useStartDraft } from '@/components/timeline/experiences/useStartDraft';
import { draftPath, experiencePath, useTimelineState } from '@/components/timeline/experiences/navigation';
import { SourceIconProvider } from '@/components/timeline/immersive/SourceIconProvider';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { getRuntimeConfig } from '@/runtime/config';
import { formatMemoryTimeRange } from '@/utils/memory-time';
import { resolveTimelineAssetUrl } from '@/utils/timelineAssetUrl';
import { cn } from '@/lib/utils';

const filters = ['all', 'ongoing', 'completed', 'drafts', 'suggestions', 'hidden', 'dismissed'] as const;
type Filter = typeof filters[number];

export default function ExperiencesPage() {
  const {t} = useTranslation('app');
  const {hidden, settings: openSettings} = useTimelineState();
  const [filter, setFilter] = useState<Filter>(hidden ? 'hidden' : 'all');
  const [finding, setFinding] = useState(false);
  const [settings, setSettings] = useState(openSettings === true);
  const [generation, setGeneration] = useState(0);
  const draft = useStartDraft();
  return <SourceIconProvider><main className="memory-theme-surface h-full overflow-y-auto">
    <div className="mx-auto w-full max-w-[960px] space-y-6 px-5 py-7 sm:px-8">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">{t('timeline.curate.title')}</h1>
        <div className="flex gap-2">
          <Button size="sm" variant="ghost" aria-expanded={settings} aria-label={t('timeline.curate.settings')} onClick={() => setSettings(value => !value)}><Settings2 size={16}/></Button>
          <Button size="sm" onClick={() => setFinding(true)}><Search size={15}/>{t('timeline.curate.start')}</Button>
        </div>
      </header>
      <Description draft={draft}/>
      {settings && <Settings onChanged={() => setGeneration(value => value + 1)}/>}
      <div className="flex gap-1 overflow-x-auto" role="group" aria-label={t('timeline.curate.filter')}>
        {filters.map(name => <button type="button" key={name} aria-pressed={filter === name} onClick={() => setFilter(name)}
          className={cn('whitespace-nowrap rounded-md px-3 py-1.5 text-sm hover:bg-muted', filter === name ? 'bg-muted font-medium' : 'text-muted-foreground')}>
          {t(`timeline.curate.filters.${name}`)}
        </button>)}
      </div>
      {filter === 'drafts' ? <Drafts/> : filter === 'suggestions' || filter === 'dismissed'
        ? <Suggestions key={filter + generation} dismissed={filter === 'dismissed'}/> : <Experiences key={filter} filter={filter}/>}
    </div>
    {finding && <HistoryReader onClose={() => setFinding(false)} busy={draft.busy} onChoose={ids => void draft.start({event_ids: ids})}/>}
  </main></SourceIconProvider>;
}

function Description({draft}: {draft: ReturnType<typeof useStartDraft>}) {
  const {t} = useTranslation('app');
  const [text, setText] = useState('');
  const [from, setFrom] = useState('');
  const [until, setUntil] = useState('');
  useTimelineInvalidation(() => {setText(''); setFrom(''); setUntil('');});
  return <details className="text-sm">
    <summary className="cursor-pointer text-muted-foreground hover:text-foreground">{t('timeline.curate.describe')}</summary>
    <form className="mt-3 flex flex-wrap items-end gap-3" onSubmit={event => {
      event.preventDefault();
      const {start, end} = localDateBounds(from, until);
      void draft.start({query_text: text.trim(), time_start: start, time_end: end});
    }}>
      <Input className="min-w-48 flex-1" aria-label={t('timeline.curate.description')} placeholder={t('timeline.curate.description')}
        required maxLength={256} value={text} onChange={event => setText(event.target.value)}/>
      <label className="space-y-1 text-xs">{t('timeline.find.from')}
        <Input type="date" value={from} max={until} onChange={event => setFrom(event.target.value)}/>
      </label>
      <label className="space-y-1 text-xs">{t('timeline.find.until')}
        <Input type="date" value={until} min={from} onChange={event => setUntil(event.target.value)}/>
      </label>
      <Button type="submit" disabled={!text.trim() || draft.busy}>{t('timeline.curate.startDraft')}</Button>
    </form>
  </details>;
}

function Settings({onChanged}: {onChanged: () => void}) {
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
  const change = async (payload: Parameters<typeof experienceApi.organization>[0]) => {
    await update(payload); onChanged();
  };
  return <fieldset disabled={busy || (!!data && readOnly)} className="flex flex-wrap items-center gap-4 rounded-lg border p-4 text-sm">
    {data && <>
      {readOnly && <p className="w-full text-muted-foreground">{t('timeline.curate.localOnly')}</p>}
      <label className="flex items-center gap-2"><input type="checkbox" checked={data.enabled} onChange={e => void change({enabled: e.target.checked})}/>{t('timeline.curate.discover')}</label>
      <label className="flex items-center gap-2"><input type="checkbox" disabled={!data.enabled} checked={data.model_enabled} onChange={e => void change({model_enabled: e.target.checked})}/>{t('timeline.curate.enhance')}</label>
      <span className="text-xs text-muted-foreground">{t(`timeline.curate.status.${data.status}`)} {data.updated_at ? new Date(data.updated_at * 1000).toLocaleString(i18n.language) : ''}</span>
    </>}
    <Button size="sm" variant="outline" disabled={data?.status === 'running' || data?.status === 'disabled'} onClick={() => void change(data ? {refresh:true} : undefined)}>
      {t(data ? 'timeline.curate.refresh' : 'timeline.review.retry')}
    </Button>
  </fieldset>;
}

function Experiences({filter}: {filter: ExperienceFilter}) {
  const {t} = useTranslation('app');
  const page = usePages(filter, cursor => experienceApi.list(filter, cursor));
  return <div className="divide-y border-t">
    {page.items.map(item => <Row key={item.experience_id} to={experiencePath(item.experience_id)} hidden={filter === 'hidden'}
      title={titleOf(item, t('timeline.curate.untitled'))} pinned={item.user_pinned} note={item.user_note}
      cover={item.user_cover_asset_ref} start={item.time_start} end={item.time_end}
      meta={t(`timeline.curate.filters.${item.progress}`) + ' · ' + t('timeline.review.records', {count: item.source_event_count})}/>)}
    {!page.loading && !page.failed && !page.items.length && <p className="py-8 text-sm text-muted-foreground">{t('timeline.curate.empty')}</p>}
    <PageFooter page={page}/>
  </div>;
}

function Drafts() {
  const {t} = useTranslation('app');
  const page = usePages('drafts', experienceApi.drafts);
  return <div className="divide-y border-t">
    {page.items.map(item => <Row key={item.draft_id} to={draftPath(item.draft_id)} title={item.title || t('timeline.curate.untitled')}
      cover={item.user_cover_asset_ref} start={item.time_start} end={item.time_end}/>)}
    {!page.loading && !page.failed && !page.items.length && <p className="py-8 text-sm text-muted-foreground">{t('timeline.curate.noDrafts')}</p>}
    <PageFooter page={page}/>
  </div>;
}

function Row({to, title, pinned, note, cover, start, end, meta, hidden}: {
  to: string; title: string; pinned?: boolean; note?: string | null; cover?: string | null;
  start: number; end: number; meta?: string; hidden?: boolean;
}) {
  const {i18n} = useTranslation('app');
  const url = resolveTimelineAssetUrl(cover);
  return <Link to={to} state={{hidden}} className="flex items-center gap-4 rounded-sm px-2 py-5 hover:bg-muted/50 focus-visible:ring-2">
    {url && <ProtectedImage src={url} className="h-16 w-20 shrink-0 rounded-md object-cover" alt=""/>}
    <div className="min-w-0 flex-1 space-y-1">
      <h2 className="text-lg font-medium wrap-anywhere">{pinned && <Pin className="mr-2 inline text-primary" size={15}/>}{title}</h2>
      {note && <p className="line-clamp-2 text-sm wrap-anywhere">{note}</p>}
      <div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
        <time>{formatMemoryTimeRange(start, end, i18n.language)}</time>{meta}
      </div>
    </div>
    <ChevronRight className="text-muted-foreground" size={16}/>
  </Link>;
}
