import { Link } from 'react-router';
import { HistoryReader, type HistorySearch } from '@/components/timeline/HistoryReader';
import { experiencePath, useTimelineState, type CalendarReturn } from '@/components/timeline/experiences/navigation';
import { useStartDraft } from '@/components/timeline/experiences/useStartDraft';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { SourceIconProvider } from '@/components/timeline/immersive/SourceIconProvider';
import { MonthReader } from '@/components/timeline/album/MonthReader';
import type { ReviewBookmark } from '@/components/timeline/album/useReviewReading';
import type { TrialLog } from '@/components/timeline/album/BlindReading';
import { asEventHandler } from '@/utils/as-event-handler';
import { useAppNavigate as useNavigate } from '@/hooks/useAppNavigate';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { getErrorMessage } from '@/utils/error-handler';
import React, { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { useTranslation } from "react-i18next";


import { memoryApi } from "@/api/modules/memory";
import { manualEntriesApi, type ManualEntry } from "@/api/modules/manualEntries";
import {
  timelineApi,
  type TimelineMoodCalendarDay,
  type TimelineStandoutItem,
  type TimelineViewportResponse,
  type TimelineReviewPeriod,
} from "@/api/modules/timeline";
import type { TimelineCoverChangeRequest } from "@/components/timeline/immersive/CoverPickerSheet";
import { HourDetail } from "@/components/timeline/immersive/HourDetail";
import { PeriodCard } from "@/components/timeline/immersive/PeriodCard";
import { QuickEntrySheet } from "@/components/timeline/manual-entries/QuickEntrySheet";
import { LoadingSpinner } from "@/components/ui/loading-spinner";
import { useChatShellStore } from "@/stores";
import { BookOpen, ChevronRight, Feather } from "lucide-react";

import {
  clampToCurrentPeriod, formatDateRange, formatWindowLabel, getCurrentPeriodStart, getPeriodEnd, isoDateForTimestamp,
  monthKeyForDate, parsePeriodInputValue, shiftPeriodStart, alignMoment, type TimelineScale,
} from '@/domain/timeline/calendarWindow';
import { useReviewFocus, type ReviewTarget } from './timeline/useReviewFocus';
import { useRecentWindow } from './timeline/useRecentWindow';
import './timeline/review-focus.css';

type ReviewLocation = CalendarReturn['trail'][number];
const NO_ENTRIES: ManualEntry[] = [];
const NO_MOOD_DAYS: TimelineMoodCalendarDay[] = [];
const NO_STANDOUT_ITEMS: TimelineStandoutItem[] = [];

export const TimelinePage: React.FC = () => {
  const { t, i18n } = useTranslation("app");
  const navigate = useNavigate();
  const timelineLocale = i18n.resolvedLanguage || i18n.language || "en";
  const setActivePanel = useChatShellStore((state) => state.setActivePanel);
  const setTimelinePanel = useChatShellStore((state) => state.setTimelinePanel);

  const {calendar: location, fromExperience, hidden} = useTimelineState();
  const [origin] = useState(location);
  const [scale, setScale] = useState<TimelineScale>(origin?.scale ?? 'day');
  const [trials] = useState<TrialLog>(() => new Map());
  const [trialStart,setTrialStart] = useState<number>();
  const [importJobId,setImportJobId] = useState(origin?.importJobId);
  const [recent, setRecent] = useState(origin?.recent === true && !origin.importJobId);
  const rolling = useRecentWindow(scale === 'month' && recent && !importJobId);
  const [albumRevision,setAlbumRevision] = useState(0);
  const [history, setHistory] = useState<{eventId?: string; initialSearch?: HistorySearch}>();
  const timezone = origin?.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone;
  const [calendarStart, setViewportStart] = useState<number>(
    () => origin?.start ?? getCurrentPeriodStart("day"),
  );
  const viewportStart = rolling ? getCurrentPeriodStart('month') : calendarStart;
  const windowStart = rolling?.start ?? viewportStart;
  const scrollRef = useRef<HTMLDivElement>(null);
  const viewportRequest = useRef<AbortController | null>(null);
  const [anchor, setAnchor] = useState(() => ({
    moment: origin?.moment ?? origin?.start ?? Math.floor(Date.now() / 1000),
    eventId: origin?.eventId,
    episodeId: origin?.episodeId,
  }));
  const [trail, setTrail] = useState<ReviewLocation[]>(origin?.trail ?? []);
  // Keep grants and handles out of the serialized calendar breadcrumb.
  const bookmarks = useRef(new WeakMap<ReviewLocation,ReviewBookmark>());
  const [returnReading,setReturnReading] = useState<ReviewBookmark>();
  useEffect(() => {
    // A mounted MonthReader owns the one-time navigation handoff from here.
    if (returnReading) setReturnReading(undefined);
  },[returnReading]);
  useTimelineInvalidation(() => {
    bookmarks.current = new WeakMap();
    setReturnReading(undefined);
  },{includePlugins:true});
  const [topicSelections, setTopicSelections] = useState<Record<string, string>>(origin?.topics ?? {});
  const [viewportError, setViewportError] = useState(false);
  const scope = JSON.stringify([scale, viewportStart, rolling?.through, timezone, timelineLocale]);
  const beginRequest = useRequestOwner(scope);
  const draft = useStartDraft(scope);
  const [entrySheetOpen, setEntrySheetOpen] = useState(false);
  const [editingEntry, setEditingEntry] = useState<ManualEntry | null>(null);
  const [manualSnapshot, setManualSnapshot] = useState<{scope:string; entries:ManualEntry[]; failed?:boolean} | null>(null);
  const [viewportSnapshot, setViewportSnapshot] = useState<{scope: string; data: TimelineViewportResponse} | null>(null);
  const [sidebarSnapshot, setSidebarSnapshot] = useState<{scope:string; mood:TimelineMoodCalendarDay[]; standout:TimelineStandoutItem[]} | null>(null);
  const manualEntries = manualSnapshot?.scope === scope ? manualSnapshot.entries : NO_ENTRIES;
  const notesReady = manualSnapshot?.scope === scope && !manualSnapshot.failed;
  const notesFailed = manualSnapshot?.scope === scope && manualSnapshot.failed;
  const viewport = viewportSnapshot?.scope === scope ? viewportSnapshot.data : null;
  const moodDays = sidebarSnapshot?.scope === scope ? sidebarSnapshot.mood : NO_MOOD_DAYS;
  const standoutItems = sidebarSnapshot?.scope === scope ? sidebarSnapshot.standout : NO_STANDOUT_ITEMS;
  const [loading, setLoading] = useState(!viewport);
  const [pendingAction, setPendingAction] = useState<Record<string, "pin" | "hide" | null>>({});
  const [coverSaving, setCoverSaving] = useState(false);

  const viewportEnd = rolling?.end ?? getPeriodEnd(scale, viewportStart);
  const currentPeriodStart = getCurrentPeriodStart(scale);
  const isCurrentPeriod = viewportStart === currentPeriodStart;
  const canGoNext = shiftPeriodStart(scale, viewportStart, 1) <= currentPeriodStart;
  const dateLabel = rolling ? formatDateRange(windowStart, viewportEnd, timelineLocale)
    : formatWindowLabel(scale, viewportStart, viewportEnd, timelineLocale);

  const loadViewport = useCallback(async (silent = false) => {
    const isCurrent = beginRequest('viewport');
    if (!isCurrent()) return;
    if (scale === 'month') {
      setViewportSnapshot(null);
      setLoading(false);
      setViewportError(false);
      if (silent) setAlbumRevision(value => value + 1);
      return;
    }
    if (!silent) setLoading(true);
    setViewportError(false);
    viewportRequest.current?.abort();
    const controller = new AbortController();
    viewportRequest.current = controller;
    try {
      const response = await timelineApi.getViewport({
        scale,
        start: viewportStart,
        end: viewportEnd,
        locale: timelineLocale,
        focus: "self",
        timezone,
        signal: controller.signal,
      });
      if (isCurrent()) setViewportSnapshot({ scope, data: response });
    } catch (error) {
      if (!isCurrent() || controller.signal.aborted) return;
      setViewportSnapshot(null);
      setViewportError(true);
      toast.error(
        t("timeline.errors.loadFailed", {
          message: getErrorMessage(error) || "unknown",
          defaultValue: "Failed to load timeline",
        })
      );
    } finally {
      if (isCurrent()) setLoading(false);
    }
  }, [beginRequest, scope, scale, viewportStart, viewportEnd, timezone, timelineLocale, t, setViewportSnapshot]);

  const loadManualEntries = useCallback(async () => {
    const isCurrent = beginRequest('entries');
    if (!isCurrent()) return;
    if (scale !== 'day' && scale !== 'hour') { setManualSnapshot({ scope, entries: NO_ENTRIES }); return; }
    try {
      const entries = await manualEntriesApi.list({
        timeStart: viewportStart,
        timeEnd: viewportEnd,
      });
      if (isCurrent()) setManualSnapshot({ scope, entries });
    } catch {
      if (isCurrent()) setManualSnapshot({ scope, entries: NO_ENTRIES, failed:true });
    }
  }, [beginRequest, scope, scale, viewportStart, viewportEnd, setManualSnapshot]);

  const loadSidebar = useCallback(async () => {
    const isCurrent = beginRequest('sidebar');
    if (!isCurrent()) return;
    if (scale !== 'week') {
      setSidebarSnapshot({ scope, mood: NO_MOOD_DAYS, standout: NO_STANDOUT_ITEMS });
      return;
    }
    try {
      const standout = await timelineApi.getStandout({
        periodStart: viewportStart,
        periodEnd: viewportEnd,
        limit: 3,
        locale: timelineLocale,
        timezone,
      });
      if (isCurrent()) setSidebarSnapshot({ scope, mood: NO_MOOD_DAYS, standout: standout.items ?? [] });
    } catch {
      /* sidebar is best-effort; failures don't block the main pane */
    }
  }, [beginRequest, scope, scale, timezone, viewportStart, viewportEnd, timelineLocale, setSidebarSnapshot]);

  useEffect(() => {
    setActivePanel("timeline");
  }, [setActivePanel]);

  useEffect(() => {
    setPendingAction({});
    setCoverSaving(false);
  }, [scope]);

  useEffect(() => {
    void loadViewport();
    return () => viewportRequest.current?.abort();
  }, [loadViewport, scope]);

  const { restore, unavailable } = useReviewFocus({
    viewport, scrollRef, origin, entriesReady: notesReady, month: scale === 'month',
  });

  useEffect(() => {
    void loadSidebar();
  }, [loadSidebar]);

  useEffect(() => {
    void loadManualEntries();
  }, [loadManualEntries]);

  useTimelineInvalidation(() => {
    beginRequest('viewport'); beginRequest('entries'); beginRequest('sidebar');
    viewportRequest.current?.abort();
    setViewportSnapshot(null); setSidebarSnapshot(null); setManualSnapshot(null);
    setLoading(true);
  });
  useCenterRefresh(() => Promise.all([loadViewport(true), loadManualEntries(), loadSidebar()]), ["timeline","memory","sources", 'chat']);

  const handleTogglePinned = async (episodeId: string, nextPinned: boolean) => {
    const isCurrent = beginRequest(`feedback:${episodeId}`);
    if (!isCurrent()) return;
    setPendingAction((s) => ({ ...s, [episodeId]: "pin" }));
    try {
      await memoryApi.annotateEpisode(episodeId, { user_pinned: nextPinned });
      if (!isCurrent()) return;
      // Optimistic local update so the ♡ flips immediately
      setViewportSnapshot((current) => {
        if (current?.scope !== scope) return current;
        return {
          ...current,
          data: { ...current.data, clusters: current.data.clusters.map((c) =>
            c.episode_id === episodeId ? { ...c, user_pinned: nextPinned } : c
          ) },
        };
      });
      await loadSidebar();
    } catch (error) {
      if (!isCurrent()) return;
      toast.error(
        t("timeline.errors.feedbackFailed", {
          message: getErrorMessage(error) || "unknown",
          defaultValue: "Failed to update",
        })
      );
    } finally {
      if (isCurrent()) setPendingAction((s) => ({ ...s, [episodeId]: null }));
    }
  };

  const handleHide = async (episodeId: string) => {
    const isCurrent = beginRequest(`feedback:${episodeId}`);
    if (!isCurrent()) return;
    setPendingAction((s) => ({ ...s, [episodeId]: "hide" }));
    try {
      await memoryApi.forgetEpisode(episodeId, false);
      if (!isCurrent()) return;
      setViewportSnapshot((current) => {
        if (current?.scope !== scope) return current;
        return {
          ...current,
          data: { ...current.data, clusters: current.data.clusters.filter((c) => c.episode_id !== episodeId) },
        };
      });
      await loadSidebar();
      toast.success(
        t("timeline.immersive.hideConfirm", { defaultValue: "已隐藏" })
      );
    } catch (error) {
      if (!isCurrent()) return;
      toast.error(
        t("timeline.errors.feedbackFailed", {
          message: getErrorMessage(error) || "unknown",
          defaultValue: "Failed to hide",
        })
      );
    } finally {
      if (isCurrent()) setPendingAction((s) => ({ ...s, [episodeId]: null }));
    }
  };

  const handleChangeCover = useCallback(async (payload: TimelineCoverChangeRequest) => {
    const isCurrent = beginRequest('cover');
    if (!isCurrent()) return;
    setCoverSaving(true);
    try {
      const cover = await timelineApi.setCoverPreference({
        scale,
        start: viewportStart,
        end: viewportEnd,
        mode: payload.mode,
        asset_ref: payload.asset_ref,
        source: payload.source,
        locale: timelineLocale,
      });
      if (!isCurrent()) return;
      setViewportSnapshot(current => current?.scope === scope
        ? { ...current, data: { ...current.data, cover } } : current);
      toast.success(t("timeline.cover.saved", { defaultValue: "封面已更新" }));
    } catch (error) {
      if (!isCurrent()) return;
      toast.error(
        t("timeline.errors.coverFailed", {
          message: getErrorMessage(error) || "unknown",
          defaultValue: "封面更新失败：{{message}}",
        })
      );
    } finally {
      if (isCurrent()) setCoverSaving(false);
    }
  }, [beginRequest, scope, scale, timelineLocale, t, viewportEnd, viewportStart, setViewportSnapshot]);

  const handleUploadCover = useCallback(async (file: File): Promise<string> => {
    try {
      const uploaded = await manualEntriesApi.uploadAsset(file);
      return uploaded.asset_ref;
    } catch (error) {
      toast.error(
        t("timeline.errors.coverUploadFailed", {
          message: getErrorMessage(error) || "unknown",
          defaultValue: "封面图片上传失败：{{message}}",
        })
      );
      throw error;
    }
  }, [t]);

  const focusMoment = useCallback((moment: number, eventId?: string) => {
    setAnchor({moment, eventId, episodeId: undefined});
  }, []);

  const jump = useCallback((next: TimelineScale, moment: number, target: ReviewTarget = {}, toRecent = false) => {
    setTrialStart(undefined);
    setRecent(toRecent);
    if (toRecent) setImportJobId(undefined);
    const start = clampToCurrentPeriod(next, getCurrentPeriodStart(next, new Date(moment * 1000)));
    setAnchor({moment, eventId: target.eventId, episodeId: target.episodeId});
    setScale(next);
    setViewportStart(start);
    restore(next === 'day' || next === 'hour' ? target : {focusId:target.focusId, top:target.top});
  }, [restore]);

  const showRecent = useCallback(() => {
    setTrail([]);
    jump('month', Math.floor(Date.now()/1000), {}, true);
  }, [jump]);

  const handleSelectDate = useCallback((isoDate: string) => {
    const picked = parsePeriodInputValue('day', isoDate);
    if (picked == null) return;
    setTrail([]);
    jump(scale, alignMoment('day', picked, anchor.moment));
  }, [scale, anchor.moment, jump]);

  const drill = useCallback((next: TimelineScale, moment: number, target: ReviewTarget, focusId?: string, bookmark?: ReviewBookmark) => {
    const trigger = document.activeElement?.id;
    const entry: ReviewLocation = {
      scale, start: viewportStart, scrollTop: scrollRef.current?.scrollTop ?? 0, ...anchor, recent,
      focusId: focusId ?? (trigger?.startsWith('review-') ? trigger : undefined),
    };
    if (bookmark) bookmarks.current.set(entry,bookmark);
    setTrail(current => [...current,entry]);
    jump(next, moment, target);
  }, [scale, viewportStart, anchor, jump, recent]);

  const selectPeriod = (period: TimelineReviewPeriod) => {
    const aligned = alignMoment(period.scale, period.target_start, anchor.moment);
    const moment = aligned < period.start || aligned >= period.end ? period.start : aligned;
    drill(period.scale, moment, {}, `review-period-${period.target_start}`);
  };

  const returnToPeriod = (index: number) => {
    const entry = trail[index];
    if (!entry) return;
    setReturnReading(bookmarks.current.get(entry));
    bookmarks.current.delete(entry);
    setTrail(current => current.slice(0, index));
    setAnchor({moment: entry.moment ?? entry.start, eventId: entry.eventId, episodeId: entry.episodeId});
    setScale(entry.scale);
    setRecent(!!entry.recent);
    setViewportStart(entry.start);
    restore({top:entry.scrollTop, focusId:entry.focusId, eventId:entry.scale === 'day' ? entry.eventId : undefined});
  };

  const handleScaleChange = useCallback((next: TimelineScale) => {
    if (next === scale) return;
    if (next === 'month' && !importJobId && anchor.moment >= getCurrentPeriodStart('month')) {
      showRecent();
      return;
    }
    setTrail([]);
    jump(next, anchor.moment, {
      eventId: anchor.eventId,
      episodeId: next === 'hour' ? undefined : anchor.episodeId,
    });
  }, [scale, anchor, jump, showRecent, importJobId]);

  const selectWindow = useCallback((start: number) => {
    if (start === viewportStart && !recent) return;
    setTrail([]);
    jump(scale, alignMoment(scale, start, anchor.moment));
  }, [anchor.moment, jump, scale, viewportStart, recent]);

  const handlePrevious = useCallback(() => {
    selectWindow(shiftPeriodStart(scale, viewportStart, -1));
  }, [scale, viewportStart, selectWindow]);

  const handleNext = useCallback(() => {
    selectWindow(clampToCurrentPeriod(scale, shiftPeriodStart(scale, viewportStart, 1)));
  }, [scale, viewportStart, selectWindow]);

  const handleSelectStandoutEpisode = useCallback((episodeId: string) => {
    const item = standoutItems.find(row => row.episode_id === episodeId);
    if (item) drill('day', item.start, {episodeId});
  }, [standoutItems, drill]);

  const handleSelectFromDateInput = useCallback((value: string) => {
    const parsed = parsePeriodInputValue(scale, value);
    if (parsed != null) selectWindow(clampToCurrentPeriod(scale, parsed));
  }, [scale, selectWindow]);
  const position = useCallback((eventId?: string, top?: number): CalendarReturn => ({
    scale, start: viewportStart, scrollTop: top ?? scrollRef.current?.scrollTop ?? 0,
    trail, timezone, topics: topicSelections, importJobId, recent, ...anchor,
    eventId: scale === 'day' || scale === 'hour' ? eventId ?? anchor.eventId : anchor.eventId,
    focusId: document.activeElement?.id.startsWith('review-') ? document.activeElement.id : undefined,
  }), [scale, viewportStart, trail, timezone, topicSelections, anchor, importJobId, recent]);
  const remember = (eventId?: string, top?: number, moment?: number) => {
    const calendar = position(eventId, top);
    if (moment !== undefined) calendar.moment = moment;
    setTimelinePanel({resume:calendar});
    navigate('/timeline', {replace:true, state:{calendar, fromExperience, hidden}});
    return calendar;
  };
  const handleOpenExperience = (id: string, eventId?: string, top?: number, moment?: number) => {
    const calendar = remember(eventId, top, moment);
    navigate(experiencePath(id), {state:{calendar, eventId}});
  };
  const handleOrganizeExperience = (ids: string[], top?: number) => {
    if (ids.length) void draft.start({event_ids: ids}, remember(ids[0], top));
  };
  const handleSubmitQuery = useCallback(() => setHistory({}), []);

  const { selectedRangeStart, selectedRangeEnd } = (() => {
    const end = new Date(viewportEnd * 1000);
    // viewportEnd is exclusive (next-period start) — step back one second to
    // get the last covered date.
    end.setSeconds(end.getSeconds() - 1);
    return {
      selectedRangeStart: isoDateForTimestamp(windowStart),
      selectedRangeEnd: isoDateForTimestamp(Math.floor(end.getTime() / 1000)),
    };
  })();

  // Push all timeline state into the shell store for Sidebar + AppTitleBar
  useEffect(() => {
    setTimelinePanel({
      rememberPosition: () => setTimelinePanel({ resume: position() }),
      monthForCalendar: monthKeyForDate(viewportStart),
      selectedDate: isoDateForTimestamp(anchor.moment),
      selectedRangeStart,
      selectedRangeEnd,
      moodDays,
      standoutItems,
      onSelectDate: handleSelectDate,
      onSelectStandoutEpisode: handleSelectStandoutEpisode,
      scale,
      dateLabel,
      viewportStart: windowStart,
      canGoNext,
      onScaleChange: handleScaleChange,
      onPrevious: handlePrevious,
      onNext: handleNext,
      onOpenHistory: handleSubmitQuery,
      onSelectFromDateInput: handleSelectFromDateInput,
    });
  }, [
    viewportStart,
    windowStart,
    anchor.moment,
    selectedRangeStart,
    selectedRangeEnd,
    moodDays,
    standoutItems,
    scale,
    dateLabel,
    canGoNext,
    handleSelectDate,
    handleSelectStandoutEpisode,
    handleScaleChange,
    handlePrevious,
    handleNext,
    handleSubmitQuery,
    handleSelectFromDateInput,
    setTimelinePanel,
    position,
  ]);

  // Global "n" hotkey opens the quick-entry sheet — only when no input
  // already has focus (otherwise typing "n" in the search box would
  // hijack the keystroke).
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'n' && e.key !== 'N') return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const active = document.activeElement;
      if (active?.closest('[role="dialog"],[role="alertdialog"]')) return;
      const tag = active?.tagName?.toLowerCase();
      if (tag === 'input' || tag === 'textarea' || (active as HTMLElement)?.isContentEditable) {
        return;
      }
      e.preventDefault();
      setEntrySheetOpen(true);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const handleEntrySaved = useCallback((savedEntry?: ManualEntry) => {
    if (scale === 'month') setAlbumRevision(value => value + 1);
    // Re-fetch entries (primary timeline placement) + viewport (so any
    // L2-derived clusters reflect the new event) + sidebar.
    void loadManualEntries();
    void loadViewport();
    void loadSidebar();
    setEditingEntry(null);
    if (savedEntry && typeof savedEntry.event_at === 'number') {
      const inCurrentViewport =
        (scale === 'day' || scale === 'hour') &&
        savedEntry.event_at >= viewportStart &&
        savedEntry.event_at < viewportEnd;
      if (!inCurrentViewport) {
        toast(
          t('timeline.manualEntry.savedOutsideViewport', {
            defaultValue: '已保存至 {{date}}',
            date: isoDateForTimestamp(savedEntry.event_at),
          }),
          {
            action: {
              label: t('timeline.manualEntry.jumpToEntry', { defaultValue: '查看当天' }),
              onClick: () => {
                setTrail([]);
                jump('day', savedEntry.event_at, {eventId: savedEntry.l1_event_id ?? undefined});
              },
            },
          },
        );
      }
    }
  }, [jump, loadManualEntries, loadViewport, loadSidebar, scale, viewportStart, viewportEnd, t]);

  const handleEditEntry = useCallback((entry: ManualEntry) => {
    setEditingEntry(entry);
    setEntrySheetOpen(true);
  }, []);

  const handleDeleteEntry = useCallback(async (entryId: string) => {
    try {
      await manualEntriesApi.remove(entryId);
      toast.success(t('timeline.manualEntry.deletedToast', { defaultValue: '已删除' }));
    } catch (err) {
      toast.error(
        t('timeline.manualEntry.errors.deleteFailed', {
          defaultValue: '删除失败',
          message: getErrorMessage(err),
        }),
      );
    }
  }, [t]);

  return (
    <SourceIconProvider><main className="relative flex h-full min-h-0 flex-col overflow-hidden bg-[hsl(var(--chat-surface))]">
      {/* Block layout (not flex) so PeriodCard/HourDetail fill the column width
          when the sidebar's secondary panel collapses. With flex-row, children
          size to content, leaving a white strip on the right after the
          sidebar shrinks. */}
      <div ref={scrollRef} className="timeline-review-scroll min-h-0 flex-1 overflow-y-auto scrollbar-gutter-stable" aria-busy={loading}>
        {trail.length > 0 ? <nav aria-label={t('timeline.period.returnTo')} className="mx-auto flex w-full max-w-[1180px] flex-wrap items-center gap-2 px-5 pt-6 text-[12px] text-muted-foreground sm:px-8 lg:px-10">
          {trail.map((entry, index) => <React.Fragment key={`${entry.scale}-${entry.start}`}><button type="button" onClick={() => returnToPeriod(index)} className="rounded hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">{entry.recent ? t('timeline.album.recent') : formatWindowLabel(entry.scale, entry.start, getPeriodEnd(entry.scale, entry.start), timelineLocale)}</button><ChevronRight className="h-3 w-3" aria-hidden="true" /></React.Fragment>)}
        </nav> : null}
        {fromExperience && <Link className="inline-flex px-5 pt-5 text-sm text-primary" to={experiencePath(fromExperience)} state={{hidden, eventId:origin?.eventId}}>{t('timeline.find.openExperience')}</Link>}
        {notesFailed && <div role="alert" className="mx-auto flex max-w-[1180px] items-center gap-3 px-5 pt-5 text-sm sm:px-8 lg:px-10">
          {t('timeline.readDay.notesFailed')}
          <button type="button" className="text-primary underline" onClick={() => { setManualSnapshot(null); void loadManualEntries(); }}>
            {t('timeline.review.retry')}
          </button>
        </div>}
        {unavailable && <p className="px-5 pt-5 text-sm text-muted-foreground" role="alert">{t('timeline.curate.unavailable')}</p>}
        {isCurrentPeriod && !rolling ? (
          <div className="mx-auto -mb-3 flex w-full max-w-[1180px] items-center gap-2 px-5 pt-5 text-[12px] text-muted-foreground sm:px-8 lg:px-10">
            <span className="inline-block h-1.5 w-1.5 rounded-full bg-primary/75" aria-hidden="true" />
            <span>{t('timeline.period.inProgress', { defaultValue: '进行中' })}</span>
            {scale === 'day' && <button type="button" className="ml-auto inline-flex items-center gap-1.5 text-primary hover:underline"
              onClick={showRecent}><BookOpen className="size-3.5"/>{t('timeline.album.recent')}</button>}
            {scale === 'day' && <button type="button" className="ml-2 hover:underline"
              onClick={() => jump('month', shiftPeriodStart('month', getCurrentPeriodStart('month'), -1))}>
              {t('timeline.album.previous')}
            </button>}
          </div>
        ) : null}
        {viewport?.coverage === 'partial' && <p role="status"
          className="mx-auto w-full max-w-[1180px] px-5 pt-4 text-sm text-muted-foreground sm:px-8 lg:px-10">
          {t('timeline.find.partial')}
        </p>}
        {scale === 'month' ? (
          <MonthReader key={JSON.stringify([scope,albumRevision,importJobId])} start={windowStart} end={viewportEnd}
            recentThrough={rolling?.through} onRecent={showRecent} onCalendar={() => selectWindow(viewportStart)}
            onOrganize={handleOrganizeExperience}
            timezone={timezone} heading={dateLabel} trials={trials} blind={trialStart === viewportStart}
            importJobId={importJobId} onAll={() => setImportJobId(undefined)}
            bookmark={returnReading}
            onDay={(timestamp,mark) => drill('day', timestamp, {},undefined,mark)}
            onWeek={(timestamp,mark) => drill('week', timestamp, {},undefined,mark)}
            onMoment={(timestamp,eventId,mark) => drill('day', timestamp, {eventId},undefined,mark)}
            onOriginal={eventId => setHistory({eventId})} onExperience={handleOpenExperience}
            onFind={() => setHistory({initialSearch:{query:'',start:windowStart,end:viewportEnd}})}
            onAddNote={() => setEntrySheetOpen(true)}
            onTrial={value => {
              const next = parsePeriodInputValue('month',value);
              if (next === null || next > currentPeriodStart || monthKeyForDate(next) !== value) return;
              setTrail([]);
              jump('month',next);
              setTrialStart(next);
            }}/>
        ) : loading && !viewport ? (
          <div className="flex h-full w-full items-center justify-center gap-2 text-sm text-muted-foreground">
            <LoadingSpinner className="h-4 w-4" />
            {t("timeline.loading", { defaultValue: "加载中" })}
          </div>
        ) : viewport ? (
          scale === "hour" ? (
            <HourDetail
              onFocusMoment={focusMoment}
              onAround={id => setHistory({eventId:id})}
              onOrganize={id => handleOrganizeExperience([id])}
              viewport={viewport}
              notesReady={notesReady}
              manualEntries={manualEntries}
              onEditManualEntry={handleEditEntry}
              onDeleteManualEntry={asEventHandler(handleDeleteEntry)}
            />
          ) : (
            <PeriodCard
              scale={scale}
              viewport={viewport}
              dateLabel={dateLabel}
              onTogglePinned={handleTogglePinned}
              onHide={handleHide}
              pendingAction={pendingAction}
              onSelectPeriod={selectPeriod}
              standoutItems={standoutItems}
              onSelectStandout={item => handleSelectStandoutEpisode(item.episode_id)}
              onFocusMoment={focusMoment}
              onOpenHour={timestamp => drill('hour', timestamp, {
                eventId: getCurrentPeriodStart('hour', new Date(anchor.moment * 1000)) === getCurrentPeriodStart('hour', new Date(timestamp * 1000))
                  ? anchor.eventId : undefined,
              })}
              onOpenMoment={(timestamp, eventId) => drill('day', timestamp, {eventId})}
              selectedTopic={topicSelections[scope] ?? ''}
              onSelectTopic={topic => setTopicSelections(current => ({ ...current, [scope]: topic }))}
              notesReady={notesReady}
              manualEntries={manualEntries}
              onEditManualEntry={handleEditEntry}
              onDeleteManualEntry={asEventHandler(handleDeleteEntry)}
              onChangeCover={handleChangeCover}
              onUploadCover={handleUploadCover}
              coverSaving={coverSaving}
              calendar={position()}
              pendingDraft={draft.busy}
              onAround={eventId => setHistory({eventId})}
              onOpenExperience={handleOpenExperience}
              onOrganizeExperience={handleOrganizeExperience}
              onFindOriginals={query => setHistory({initialSearch:{query, start:viewportStart, end:viewportEnd}})}
              onOpenSources={() => navigate('/memory/sources')}
              onLatestDay={timestamp => { setTrail([]); jump('day', timestamp); }}
              onAddNote={() => setEntrySheetOpen(true)}
            />
          )
        ) : viewportError ? <div className="flex flex-col items-center gap-3 py-16 text-sm text-muted-foreground"><p>{t('timeline.period.loadError')}</p><button type="button" onClick={() => void loadViewport()} className="underline underline-offset-4">{t('timeline.review.retry')}</button></div> : null}
      </div>

      {scale === 'hour' ? <button type="button" onClick={() => setEntrySheetOpen(true)}
        aria-label={t('timeline.review.addNote')}
        className="absolute bottom-6 right-6 z-20 flex h-11 w-11 items-center justify-center rounded-full bg-primary text-primary-foreground shadow-[0_6px_18px_hsl(var(--primary)/0.22)] transition-colors hover:bg-[hsl(var(--primary)/0.92)] focus-visible:ring-2 focus-visible:ring-ring">
        <Feather className="h-5 w-5" />
      </button> : null}

      {history && <HistoryReader range={{start:windowStart, end:viewportEnd}} sources={viewport?.source_mix?.map(item => item.source_type)}
        initialSearch={history.initialSearch} initialAnchor={history.eventId} calendar={position()} onClose={() => setHistory(undefined)} busy={draft.busy}
        onChoose={ids => void draft.start({event_ids:ids}, remember())}/>}
      <QuickEntrySheet
        open={entrySheetOpen}
        existingEntry={editingEntry}
        onClose={() => { setEntrySheetOpen(false); setEditingEntry(null); }}
        onSaved={handleEntrySaved}
        initialDate={!isCurrentPeriod && (scale === 'day' || scale === 'hour') ? selectedRangeStart : undefined}
        initialLocationLabel={isCurrentPeriod && (scale === 'day' || scale === 'hour') ? viewport?.place_hints?.[0] : null}
      />
    </main></SourceIconProvider>
  );
};

export default TimelinePage;
