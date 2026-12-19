import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChevronRight, Feather, Image as ImageIcon } from "lucide-react";
import { useTranslation } from "react-i18next";
import { timelineApi, type TimelineClusterBlock, type TimelineContextBundle, type TimelineViewportResponse } from "@/api/modules/timeline";
import type { ManualEntry } from "@/api/modules/manualEntries";
import { ProtectedImage } from "@/components/media/ProtectedImage";
import { ManualNoteRow } from "./ManualNoteRow";
import { cn } from "@/lib/utils";
import { resolveTimelineAssetUrl } from "@/utils/timelineAssetUrl";
import { SourceIcon, labelForSource, observationLabel } from "./SourceIcon";
import { EvidenceReader } from "./EvidenceReader";
import { formatClock, hasOriginal, isMediaSource, readableText, sceneBody, sceneChapter, sceneTitle } from "./scene-presentation";
import './day-scene-reader.css';
import { ReviewDatePicker } from './ReviewDatePicker';

interface DaySceneReaderProps {
  viewport: TimelineViewportResponse;
  dateLabel: string;
  anchorId?: string;
  anchorTime?: number;
  placeLine?: string;
  coverUrl?: string | null;
  notesReady?: boolean;
  manualEntries: ManualEntry[];
  onOpenExperience?: (experienceId: string, focusId?: string, top?: number, moment?: number) => void;
  onOrganizeExperience?: (ids: string[], top?: number) => void;
  pendingDraft?: boolean;
  onAround?: (id: string) => void;
  onFocusMoment?: (timestamp: number, eventId?: string) => void;
  onOpenHour?: (timestamp: number) => void;
  onAddNote?: () => void;
  onFindOriginals?: (query: string) => void;
  onOpenSources?: () => void;
  onLatestDay?: (timestamp:number) => void;
  onEditManualEntry?: (entry: ManualEntry) => void;
  onDeleteManualEntry?: (entryId: string) => void;
  onOpenCover?: () => void;
}

// Each destination can have different members in the same scene.
function focusLinks(cluster: TimelineClusterBlock, anchor?: string): TimelineClusterBlock {
  if (!anchor || !cluster.experiences?.some(link => link.other_event_ids?.includes(anchor))) return cluster;
  const primary = cluster.experiences.find(link => link.experience_id === cluster.experience_id);
  return {
    ...cluster,
    // A chapter caption belongs to the default member only.
    ...(primary?.other_event_ids?.includes(anchor) ? {experience_chapter_id:null, experience_chapter_title:null} : {}),
    experiences: cluster.experiences.map(link => link.other_event_ids?.includes(anchor)
      ? {...link, event_id:anchor} : link),
  };
}

function dayPart(timestamp: number) {
  const hour = new Date(timestamp * 1000).getHours();
  if (hour < 5) return 'timeline.readDay.dawn';
  if (hour < 12) return 'timeline.day.segments.morning';
  if (hour < 17) return 'timeline.day.segments.afternoon';
  if (hour < 19) return 'timeline.readDay.dusk';
  return 'timeline.day.segments.evening';
}

function dayRows(clusters: TimelineClusterBlock[], entries: ManualEntry[]) {
  const observations = clusters
    .filter(cluster => !(cluster.source_types?.length === 1 && cluster.source_types[0] === 'manual_entry'))
    .map(cluster => ({time: cluster.time_start, cluster}));
  const notes = entries.filter(entry => !entry.deleted_at).map(entry => ({time: entry.event_at, entry}));
  return [...observations, ...notes].sort((a, b) => a.time - b.time);
}

function sameActivity(row: TimelineClusterBlock, previous: TimelineClusterBlock) {
  if (row === previous) return true;
  if (row.block_id !== previous.block_id || row.episode_id !== previous.episode_id) return false;
  const ids = row.source_event_ids ?? [];
  const before = previous.source_event_ids ?? [];
  // Transient block IDs are positional and can be reused after an insertion.
  return Boolean(row.episode_id || ids.length) && ids.length === before.length
    && ids.every((id, index) => id === before[index]);
}

export const DaySceneReader: React.FC<DaySceneReaderProps> = ({
  viewport, dateLabel, anchorId, anchorTime, placeLine, coverUrl, manualEntries, notesReady = true, onOpenExperience,
  pendingDraft, onAround, onFocusMoment, onOpenHour, onOrganizeExperience, onAddNote, onFindOriginals, onOpenSources, onLatestDay, onEditManualEntry, onDeleteManualEntry, onOpenCover,
}) => {
  const { t, i18n } = useTranslation("app");
  const rows = useMemo(() => dayRows(viewport.clusters ?? [], manualEntries), [viewport.clusters, manualEntries]);
  const latest = viewport.latest_record_at;
  const {start, end, query} = viewport.viewport;
  const scope = JSON.stringify([start, end, query]);
  const [selection, setSelection] = useState<{scope: string; row: TimelineClusterBlock; target?: string; moment: number} | null>(null);
  const selectedCluster = selection?.scope === scope
    ? viewport.clusters.find(row => sameActivity(row, selection.row))
    : undefined;
  const reading = selectedCluster && focusLinks(selectedCluster, anchorId ?? selection?.target);
  const [context, setContext] = useState<TimelineContextBundle | null>(null);
  const [contextLoading, setContextLoading] = useState(false);
  const [contextError, setContextError] = useState(false);
  const requestIdRef = useRef(0);
  const contextTriggerRef = useRef<HTMLButtonElement | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const scrollSnapshot = useRef<{ element: HTMLElement; top: number } | null>(null);
  const overview = readableText(viewport.overview?.essence_prose) || readableText(viewport.overview?.summary);
  const summary = overview && !rows.some(row => 'entry' in row
    ? row.entry.body.trim() === overview
    : [row.cluster.summary, row.cluster.slice_narrative, row.cluster.user_label, row.cluster.label, row.cluster.record_title]
      .some(value => value?.trim() === overview)) ? overview : '';
  const summaryRef = useRef<HTMLParagraphElement>(null);
  const [summaryExpanded, setSummaryExpanded] = useState(false);

  const findOriginals = () => {
    const selection = window.getSelection();
    const paragraph = summaryRef.current;
    const within = paragraph && selection && paragraph.contains(selection.anchorNode) && paragraph.contains(selection.focusNode);
    onFindOriginals?.(within ? Array.from(selection.toString().trim()).slice(0, 256).join('') : '');
  };

  const closeContext = useCallback((restoreFocus = true) => {
    requestIdRef.current += 1;
    setSelection(null); setContext(null); setContextLoading(false); setContextError(false);
    if (restoreFocus) {
      requestAnimationFrame(() => {
        const snapshot = scrollSnapshot.current;
        if (snapshot) snapshot.element.scrollTop = snapshot.top;
        contextTriggerRef.current?.focus({ preventScroll: true });
      });
    }
  }, []);
  useEffect(() => {
    if (selection && !selectedCluster) closeContext(false);
  }, [selection, selectedCluster, closeContext]);
  useEffect(() => {
    setSummaryExpanded(false);
    return () => { requestIdRef.current += 1; };
  }, [scope]);
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => { if (event.key === "Escape" && selectedCluster && !document.querySelector('[role="dialog"]')) closeContext(); };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [closeContext, selectedCluster]);
  useEffect(() => {
    if (!selectedCluster) return;
    const trigger = contextTriggerRef.current;
    const list = trigger?.closest<HTMLElement>('.timeline-records');
    if (!trigger || !list || !list.clientHeight) return;
    const offset = trigger.getBoundingClientRect().top - list.getBoundingClientRect().top;
    if (offset < 0 || offset + trigger.clientHeight > list.clientHeight) {
      list.scrollTop += offset - (list.clientHeight - trigger.clientHeight) / 2;
    }
  }, [selectedCluster]);

  const loadContext = useCallback(async (cluster: TimelineClusterBlock) => {
    const requestId = ++requestIdRef.current;
    setContext(null); setContextError(false); setContextLoading(true);
    try {
      const bundle = cluster.episode_id
        ? await timelineApi.getContext(`episode:${cluster.episode_id}`)
        : cluster.source_event_ids?.length
          ? await timelineApi.getEventContext(cluster.source_event_ids)
          : null;
      if (requestIdRef.current === requestId) setContext(bundle);
    } catch {
      if (requestIdRef.current === requestId) setContextError(true);
    } finally {
      if (requestIdRef.current === requestId) setContextLoading(false);
    }
  }, []);
  const openContext = (cluster: TimelineClusterBlock, trigger: HTMLButtonElement) => {
    contextTriggerRef.current = trigger;
    const scrollParent = rootRef.current?.closest<HTMLElement>('.overflow-y-auto');
    if (!selectedCluster && scrollParent) scrollSnapshot.current = { element: scrollParent, top: scrollParent.scrollTop };
    const target = anchorId && hasOriginal(cluster, anchorId) ? anchorId : undefined;
    const moment = target && anchorTime !== undefined ? anchorTime : cluster.time_start;
    setSelection({scope, row:cluster, target, moment});
    onFocusMoment?.(moment, target ?? cluster.source_event_ids?.[0] ?? cluster.representative_event_ids?.[0] ?? cluster.experiences?.[0]?.event_id);
    if (scrollParent) scrollParent.scrollTop = 0;
    void loadContext(cluster);
  };

  return <div ref={rootRef} className="timeline-reader min-h-full text-foreground" data-detail-open={Boolean(selectedCluster)}>
    <div className="mx-auto w-full max-w-[1180px] px-5 py-7 sm:px-8 lg:px-10">
      <header className="timeline-day-summary mb-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <ReviewDatePicker dateLabel={dateLabel} />
          <div className="flex shrink-0 items-center gap-2">
            {onAddNote ? <button type="button" onClick={onAddNote} className="inline-flex items-center gap-1.5 rounded-md px-2 py-1.5 text-[13px] text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"><Feather className="h-4 w-4" aria-hidden="true" />{t('timeline.review.addNote')}</button> : null}
            {onOpenCover ? <button type="button" onClick={onOpenCover} aria-label={t('timeline.cover.open')} className="flex h-8 w-8 items-center justify-center overflow-hidden rounded-md text-muted-foreground hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring">
              {coverUrl ? <ProtectedImage data-testid="timeline-day-cover" src={coverUrl} alt="" className="h-full w-full object-cover" /> : <ImageIcon className="h-4 w-4" />}
            </button> : null}
          </div>
        </div>
        {summary && <div className="mt-3 max-w-[860px]">
          <p ref={summaryRef} className={cn('select-text text-[15px] leading-7 text-foreground/80 wrap-anywhere',
            summary.length > 95 && !summaryExpanded && 'line-clamp-2')}>{summary}</p>
          <div className="mt-1 flex flex-wrap items-center gap-4 text-[13px] text-muted-foreground">
            {summary.length > 95 && <button type="button" onClick={() => setSummaryExpanded(value => !value)}
              aria-expanded={summaryExpanded} className="py-1 hover:text-foreground">
              {t(summaryExpanded ? 'timeline.review.less' : 'timeline.review.more')}
            </button>}
            {onFindOriginals && <button type="button" onMouseDown={event => event.preventDefault()} onClick={findOriginals}
              title={t('timeline.readDay.findHint')} className="py-1 hover:text-foreground hover:underline dark:text-primary">
              {t('timeline.readDay.findOriginals')}
            </button>}
          </div>
        </div>}
        {placeLine && <p className="mt-2 text-[13px] text-muted-foreground">{placeLine}</p>}
      </header>
      <div className="timeline-reader-layout">
        <div className="timeline-records min-w-0">
          {notesReady && !rows.length && <div className="border-t border-border/60 py-7">
            <p className="text-sm text-muted-foreground">{t('timeline.immersive.scene.emptyDayTitle')}</p>
            {onLatestDay && latest !== undefined && <button type="button" onClick={() => onLatestDay(latest)}
              className="mt-4 block max-w-xl text-left text-sm text-primary hover:underline">
              {t('timeline.readDay.latest', {date:new Date(latest * 1000).toLocaleDateString(i18n.language, {year:'numeric', month:'short', day:'numeric'})})}
              {viewport.latest_record_preview && <span className="mt-1 line-clamp-2 leading-6 text-foreground/85 wrap-anywhere">
                {viewport.latest_record_preview}
              </span>}
            </button>}
            {onAddNote && <button type="button" onClick={onAddNote} className="mt-3 text-sm text-primary hover:underline">
              {t('timeline.immersive.scene.notes.add')}
            </button>}
            {onOpenSources && <button type="button" onClick={onOpenSources} className="ms-5 mt-3 text-sm text-muted-foreground hover:underline">
              {t('timeline.readDay.sources')}
            </button>}
          </div>}
          {rows.map((row, index) => {
            const part = dayPart(row.time);
            const first = index === 0 || part !== dayPart(rows[index - 1].time);
            const key = 'entry' in row ? `note-${row.entry.entry_id}` : row.cluster.block_id || row.cluster.episode_id || row.time;
            return <React.Fragment key={key}>
              {first && <h2 className="mb-1 mt-6 flex items-center gap-4 px-2 text-[13px] font-medium text-muted-foreground first:mt-0">
                {t(part)}<span aria-hidden className="h-px grow bg-border/70" />
              </h2>}
              {'entry' in row
                ? <ManualNoteRow entry={row.entry} onAround={onAround} onOrganizeExperience={onOrganizeExperience}
                    pendingDraft={pendingDraft} onEdit={onEditManualEntry} onDelete={onDeleteManualEntry} />
                : <SceneRow cluster={row.cluster} selected={selectedCluster === row.cluster}
                    onOpen={trigger => openContext(row.cluster, trigger)} />}
            </React.Fragment>;
          })}
        </div>
        {reading ? <EvidenceReader key={reading.block_id || reading.episode_id} cluster={reading} context={context} loading={contextLoading} failed={contextError}
          targetId={selection?.target} targetTime={selection?.moment}
          onClose={() => closeContext()} onRetry={() => void loadContext(reading)} pendingDraft={pendingDraft} onAround={onAround}
          onFocusMoment={onFocusMoment} onOpenHour={onOpenHour}
          onOpenExperience={onOpenExperience && (id => {
            const eventId = reading.experiences?.find(link => link.experience_id === id)?.event_id;
            const record = context?.l1_events.find(item => item.event_id === eventId);
            if (typeof record?.timestamp === 'number') {
              onOpenExperience(id, eventId, scrollSnapshot.current?.top, record.timestamp);
            } else onOpenExperience(id, eventId, scrollSnapshot.current?.top);
          })}
          onOrganizeExperience={onOrganizeExperience && (ids => onOrganizeExperience(ids, scrollSnapshot.current?.top))} /> : null}
      </div>
    </div>
  </div>;
};

function SceneRow({ cluster, selected, onOpen }: { cluster: TimelineClusterBlock; selected: boolean; onOpen: (trigger: HTMLButtonElement) => void }) {
  const { t } = useTranslation('app');
  const sources = cluster.source_types?.length ? cluster.source_types : ['memory'];
  const source = sources[0];
  const title = sceneTitle(cluster, labelForSource(source, t));
  const body = sceneBody(cluster, title);
  const imageUrl = resolveTimelineAssetUrl(cluster.representative_asset_ref || null);
  const chapter = sceneChapter(cluster);
  const time = formatClock(cluster.time_start);
  const until = formatClock(cluster.time_end);
  const media = isMediaSource(source);
  return <button type="button" id={`scene-${cluster.block_id}`} onClick={event => onOpen(event.currentTarget)} aria-expanded={selected}
    aria-controls={selected ? 'timeline-evidence-reader' : undefined} aria-label={`${time} ${t('timeline.review.openRecord', { title })}`}
    className={cn('group grid w-full grid-cols-[40px_minmax(0,1fr)_14px] items-start gap-2 rounded-lg px-2 py-3 text-left transition-colors hover:bg-muted/50 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring sm:grid-cols-[50px_minmax(0,1fr)_14px] sm:gap-3',
      selected && 'bg-primary/7 ring-1 ring-inset ring-primary/20 dark:ring-primary/60')}>
    <span className="pt-0.5 text-[13px] leading-5 tabular-nums text-muted-foreground">
      <time>{time}</time>
      {cluster.time_end > cluster.time_start && time !== until && <time className="block text-xs">{until}</time>}
    </span>
    <span className="flex min-w-0 flex-wrap items-start gap-3">
      {imageUrl && <ProtectedImage src={imageUrl} alt="" className={cn('max-w-full rounded-md object-cover',
        media ? 'size-14' : 'h-24 w-32')} />}
      <span className="min-w-0 flex-[1_1_144px]">
        <span className="line-clamp-2 text-[16px] font-medium leading-6 wrap-anywhere">{title}</span>
        {body && <span className="timeline-row-summary mt-1 line-clamp-2 text-[14px] leading-6 text-muted-foreground wrap-anywhere dark:text-foreground/85">{body}</span>}
        <span className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px] leading-5 text-muted-foreground">
          {sources.slice(0, 3).map(type => <span key={type} className="inline-flex items-center gap-1.5">
            <SourceIcon sourceType={type} className="size-3.5" />{observationLabel(type, cluster.time_start, t)}
          </span>)}
          {cluster.event_count > 1 && <span>· {t('timeline.review.records', { count: cluster.event_count })}</span>}
          {cluster.experience_id && <span className="text-primary wrap-anywhere">
            {cluster.experience_title || t('timeline.immersive.scene.relation.untitledExperience')}{chapter && ` / ${chapter}`}
          </span>}
        </span>
      </span>
    </span>
    <ChevronRight className="mt-1 h-3.5 w-3.5 text-muted-foreground/60 group-hover:text-primary dark:text-muted-foreground" aria-hidden="true" />
  </button>;
}
