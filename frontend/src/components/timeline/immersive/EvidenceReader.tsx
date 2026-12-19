import { Checkbox } from '@/components/ui/checkbox';
import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, ArrowUpRight, Loader2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import type { TimelineClusterBlock, TimelineContextBundle } from '@/api/modules/timeline';
import { openExternalUrl } from '@/runtime/desktop';
import { ProtectedImage } from '@/components/media/ProtectedImage';
import { resolveTimelineAssetUrl } from '@/utils/timelineAssetUrl';
import { SourceIcon, isCalendarSource, labelForSource, observationLabel } from './SourceIcon';
import { cleanText, formatClock, httpUrl, readableText, sceneBody, sceneChapter, sceneTitle } from './scene-presentation';
import { NearbyMoments } from './NearbyMoments';

interface Props {
  cluster: TimelineClusterBlock;
  context: TimelineContextBundle | null;
  targetId?: string;
  targetTime?: number;
  loading: boolean;
  failed: boolean;
  onClose: () => void;
  onRetry: () => void;
  onOpenExperience?: (id: string) => void;
  onOrganizeExperience?: (ids: string[]) => void;
  onAround?: (id: string) => void;
  onFocusMoment?: (timestamp: number, eventId?: string) => void;
  onOpenHour?: (timestamp: number) => void;
  pendingDraft?: boolean;
}

interface EvidenceItem {
  archived: boolean;
  id: string;
  source: string;
  title: string;
  summary: string;
  timestamp: number;
  url: string | null;
  prompts: string[];
  count: number;
  visitCount: number | null;
}

function evidenceItems(context: TimelineContextBundle | null, individual: boolean): EvidenceItem[] {
  const records = context?.l1_events ?? [];
  const byId = new Map(records.map(item => [cleanText(item.event_id), item]));
  for (const excerpt of context?.chat_excerpts ?? []) {
    const id = cleanText(excerpt.event_id);
    byId.set(id, { ...byId.get(id), ...excerpt, event_id: id, source_type: 'chat', summary: excerpt.content });
  }
  const items: EvidenceItem[] = [];
  const pages = new Map<string, EvidenceItem>();
  for (const record of [...byId.values()].sort((left, right) =>
    (typeof left.timestamp === 'number' ? left.timestamp : 0) - (typeof right.timestamp === 'number' ? right.timestamp : 0))) {
    const source = cleanText(record.source_type) || 'memory';
    const url = httpUrl(record.url);
    const prompts = Array.isArray(record.user_prompts)
      ? record.user_prompts.filter((text): text is string => typeof text === 'string' && Boolean(text.trim())) : [];
    const item: EvidenceItem = {
      id: cleanText(record.event_id), source, archived: record.archived === true,
      title: readableText(record.title), summary: readableText(record.summary) || readableText(record.content),
      timestamp: typeof record.timestamp === 'number' ? record.timestamp : 0,
      url, prompts, count: 1,
      visitCount: typeof record.visit_count === 'number' && record.visit_count > 0 ? record.visit_count : null,
    };
    const page = cleanText(record.page_key);
    const key = !individual && url && page ? `${source}:${String(item.archived)}:${page}` : '';
    const existing = key ? pages.get(key) : undefined;
    if (existing) {
      existing.count += 1;
      existing.visitCount = existing.visitCount !== null && item.visitCount !== null ? existing.visitCount + item.visitCount : null;
      continue;
    }
    if (key) pages.set(key, item);
    items.push(item);
  }
  return items.sort((left, right) => left.timestamp - right.timestamp);
}

export function EvidenceReader({ cluster, context, targetId, targetTime, loading, failed, onClose, onRetry, onOpenExperience,
  onOrganizeExperience, pendingDraft, onAround, onFocusMoment, onOpenHour }: Props) {
  const { t } = useTranslation('app');
  const readerRef = useRef<HTMLElement>(null);
  const [visibleCount, setVisibleCount] = useState(30);
  const [preceding, setPreceding] = useState(0);
  const [centerTime, setCenterTime] = useState<number>();
  const [selecting, setSelecting] = useState(false);
  const [expanded, setExpanded] = useState(Boolean(targetId));
  const [selected, setSelected] = useState<string[]>([]);
  const grouped = useMemo(() => evidenceItems(context, false), [context]);
  const items = useMemo(() => selecting || expanded ? evidenceItems(context, true) : grouped,
    [grouped, context, selecting, expanded]);
  const choices = selected.filter(key => items.some(item => item.id === key && !item.archived));
  const source = cluster.source_types?.[0] || 'memory';
  const title = sceneTitle(cluster, labelForSource(source, t));
  const body = sceneBody(cluster, title);
  const chapter = sceneChapter(cluster);
  const photo = resolveTimelineAssetUrl(cluster.representative_asset_ref || null);
  const single = items.length === 1 && items[0].count === 1;
  const targetIndex = items.findIndex(item => item.id === targetId);
  const target = targetIndex >= 0 ? items[targetIndex] : undefined;
  const original = targetId ?? items[0]?.id;
  // Limit both sides of a deep link, even in groups with thousands of originals.
  const pageStart = Math.max(0, targetIndex - 12);
  const lower = Math.max(0, pageStart - preceding);
  const upper = pageStart + visibleCount;
  const moved = (timestamp: number, id: string) => {
    setCenterTime(timestamp);
    onFocusMoment?.(timestamp, id);
  };
  useEffect(() => {
    if (target?.timestamp) onFocusMoment?.(target.timestamp, target.id);
  }, [target?.timestamp, target?.id, onFocusMoment]);
  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      const current = readerRef.current?.querySelector<HTMLElement>('article[aria-current="true"]');
      (current ?? readerRef.current)?.focus({preventScroll:true});
      current?.scrollIntoView?.({block:'nearest'});
    });
    return () => cancelAnimationFrame(frame);
  }, [target?.id]);

  return <section ref={readerRef} tabIndex={-1} id="timeline-evidence-reader" data-testid="timeline-context-drawer"
    className="timeline-evidence outline-hidden" aria-label={t('timeline.review.details')}>
    <header className="mb-5">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <button type="button" onClick={onClose} className="inline-flex items-center gap-2 rounded-md px-1 py-1.5 text-[13px] text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
          <ArrowLeft className="h-4 w-4" aria-hidden="true" />{t('timeline.review.back')}
        </button>
        {onOpenHour && <button type="button" onClick={() => onOpenHour(centerTime ?? target?.timestamp ?? targetTime ?? cluster.time_start)}
          className="rounded-md py-1.5 text-[13px] text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
          {t('timeline.readDay.openHour')}
        </button>}
      </div>
      <div className="flex items-start gap-3">
        <div className="min-w-0"><h2 className="text-[20px] font-semibold leading-7 wrap-anywhere">{title}</h2>
          <p className="mt-2 flex flex-wrap items-center gap-1.5 text-[12px] text-muted-foreground">
            <SourceIcon sourceType={source} className="size-4" />{observationLabel(source, cluster.time_start, t)} · {formatClock(cluster.time_start)}
            {cluster.time_end > cluster.time_start ? `–${formatClock(cluster.time_end)}` : ''}
          </p>
        </div>
      </div>
      {photo && <ProtectedImage src={photo} alt="" className="mt-4 max-h-64 max-w-full rounded-lg object-contain" />}
      {body ? <p className="mt-4 text-[14px] leading-7 text-foreground/80 wrap-anywhere">{body}</p> : null}
      {cluster.experience_id ? <button type="button" onClick={() => onOpenExperience?.(cluster.experience_id!)}
        disabled={!onOpenExperience} className="mt-3 text-[12px] text-primary hover:underline disabled:text-muted-foreground">
        {cluster.experience_title || t('timeline.immersive.scene.relation.openExperience')}
        {chapter && ` / ${chapter}`}
      </button> : null}
      {cluster.experiences?.filter(item => item.experience_id !== cluster.experience_id).map(item =>
        <button key={item.experience_id} className="mt-2 block text-xs text-primary hover:underline" disabled={!onOpenExperience}
          onClick={() => onOpenExperience?.(item.experience_id)}>{item.title || t('timeline.find.openExperience')}</button>)}
    </header>
    {loading ? <p role="status" className="flex items-center gap-2 py-10 text-sm text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" />{t('timeline.immersive.scene.drawer.loading')}</p>
      : failed ? <div role="alert" className="py-6 text-sm text-muted-foreground"><p>{t('timeline.immersive.scene.drawer.failed')}</p><button type="button" onClick={onRetry} className="mt-3 text-primary hover:underline">{t('timeline.review.retry')}</button></div>
      : items.length === 0 ? <p className="border-t border-border/60 py-6 text-sm text-muted-foreground">{t('timeline.immersive.scene.drawer.empty')}</p>
      : <>
        {!single && !selecting && onAround && original && <NearbyMoments key={original} original={original} onAround={onAround} onFocusMoment={moved} />}
        <div className="mt-3 flex flex-wrap items-center gap-3 text-[13px]">
          {!single && <span className="text-muted-foreground">{t('timeline.review.records', { count: context?.l1_events.length || items.length })}</span>}
          {!selecting && grouped.some(item => item.count > 1) && <button type="button" aria-expanded={expanded}
            className="text-primary hover:underline" onClick={() => setExpanded(value => !value)}>
            {t(expanded ? 'timeline.readDay.collapse' : 'timeline.readDay.expand')}
          </button>}
          {onOrganizeExperience && single && !items[0].archived && items[0].id && <button type="button" disabled={pendingDraft}
            className="text-primary hover:underline" onClick={() => onOrganizeExperience([items[0].id])}>
            {t('timeline.readDay.keep')}
          </button>}
          {onOrganizeExperience && !single && items.some(item => !item.archived) && (selecting ? <>
            <button type="button" onClick={() => { setSelecting(false); setSelected([]); }} disabled={pendingDraft}
              className="text-muted-foreground hover:underline">{t('common.cancel')}</button>
            <button type="button" onClick={() => onOrganizeExperience(choices)} disabled={pendingDraft || !choices.length}
              className="rounded-md bg-primary px-3 py-2 text-xs text-primary-foreground disabled:opacity-50">
              {t('timeline.immersive.scene.relation.organize')} · {choices.length}
            </button>
            <span className="text-xs text-muted-foreground">{t('timeline.curate.onlySelected')}</span>
          </> : <button type="button" onClick={() => setSelecting(true)} disabled={pendingDraft}
            className="text-primary hover:underline">{t('timeline.readDay.select')}</button>)}
        </div>
        {targetId && expanded && !target && <p role="alert" className="py-3 text-sm">{t('timeline.curate.unavailable')}</p>}
        {lower > 0 && <button type="button" className="my-3 text-sm text-primary hover:underline"
          onClick={() => setPreceding(count => count + 30)}>{t('timeline.find.before')}</button>}
        <div className="divide-y divide-border/55">
          {items.slice(lower, upper).map(item => <EvidenceRecord key={item.id} item={item} current={targetId === item.id}
            compact={single && !selecting && item.title === title} onAround={single || selecting ? undefined : onAround}
            selected={choices.includes(item.id)} toggle={selecting && onOrganizeExperience && !item.archived ? (() => setSelected(choices.includes(item.id)
              ? choices.filter(id => id !== item.id) : [...choices, item.id])) : undefined} />)}
        </div>
        {items.length > upper ? <button type="button" onClick={() => setVisibleCount(count => count + 30)} className="my-4 rounded-md px-3 py-2 text-[13px] text-primary hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring">
          {t('timeline.review.loadMore', { count: items.length - upper })}
        </button> : null}
        {single && !selecting && onAround && original && <NearbyMoments key={original} original={original} onAround={onAround} onFocusMoment={moved} />}
      </>}
  </section>;
}

function EvidenceRecord({ item, current, compact, selected, toggle, onAround }: { item: EvidenceItem; current: boolean; compact: boolean; selected: boolean; toggle?: () => void; onAround?: (id: string) => void }) {
  const { t } = useTranslation('app');
  const [opening, setOpening] = useState(false);
  const agent = item.source.endsWith('_agent_history');
  const title = item.title || labelForSource(item.source, t);
  const summary = item.url && (item.summary === title || /^[(（](?:\d+ visits|访问 \d+ 次)[)）]$/.test(item.summary.slice(title.length).trim()) && item.summary.startsWith(title))
    ? '' : item.summary !== title ? item.summary : '';
  const open = async () => {
    if (!item.url || opening) return;
    setOpening(true);
    try { await openExternalUrl(item.url); }
    catch { toast.error(t('timeline.review.openFailed')); }
    finally { setOpening(false); }
  };
  if (compact && !item.archived && !item.url && !item.prompts.length && !summary && !agent) return null;
  return <article aria-current={current || undefined} tabIndex={current ? -1 : undefined}
    className="scroll-m-10 py-3 wrap-anywhere aria-[current=true]:rounded-lg aria-[current=true]:bg-primary/5 aria-[current=true]:px-3 focus-visible:ring-2 focus-visible:ring-ring">
    <div className="flex items-start gap-2.5">
      {toggle && item.id && <Checkbox className="mt-1" aria-label={title} checked={selected} onChange={toggle}/>}
      {!compact && <SourceIcon sourceType={item.source} className="mt-0.5 h-[18px] w-[18px] shrink-0" />}
      <div className="min-w-0 flex-1">
        {item.url ? <button type="button" onClick={() => void open()} disabled={opening} className="inline-flex items-start gap-1.5 rounded-sm text-left text-[14px] font-medium leading-6 hover:text-primary focus-visible:ring-2 focus-visible:ring-ring">
          {compact ? t('timeline.readDay.viewSource') : title}<ArrowUpRight className="mt-1 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        </button> : !compact && <h3 className="text-[14px] font-medium leading-6">{title}</h3>}
        {(!compact || item.url || item.archived) && <p className="mt-1 flex flex-wrap gap-x-2 text-[12px] text-muted-foreground">
          {item.archived && <span>{t('timeline.find.archived')}</span>}
          {item.url ? <span>{new URL(item.url).hostname}</span> : null}
          {!item.url || isCalendarSource(item.source) ? <span>{observationLabel(item.source, item.timestamp, t)}</span> : null}
          {item.timestamp > 0 ? <time>{formatClock(item.timestamp)}</time> : null}
          {item.visitCount !== null && item.visitCount > 1 ? <span>{t('timeline.review.visits', { count: item.visitCount })}</span>
            : item.count > 1 ? <span>{t('timeline.review.mergedRecords', { count: item.count })}</span> : null}
        </p>}
        {onAround && item.id && <button type="button" onClick={() => onAround(item.id)} className="mt-2 text-xs text-primary hover:underline">{t('timeline.find.around')}</button>}
        {item.prompts.length > 0 ? <div className="mt-4 space-y-4">
          <p className="text-[12px] text-muted-foreground">{t('timeline.review.yourRequests')}</p>
          {item.prompts.map((prompt, index) => <p key={index} className="whitespace-pre-wrap text-[14px] leading-7 text-foreground/85">{prompt}</p>)}
        </div> : summary ? <p className="mt-3 whitespace-pre-wrap text-[14px] leading-7 text-foreground/85">{summary}</p>
          : agent ? <p className="mt-3 text-[13px] text-muted-foreground">{t('timeline.review.noRequests')}</p> : null}
      </div>
    </div>
  </article>;
}
