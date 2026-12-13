import { useCallback, useEffect, useState, type RefObject } from 'react';
import type { TimelineViewportResponse } from '@/api/modules/timeline';
import type { CalendarReturn } from '@/components/timeline/experiences/navigation';

export interface ReviewTarget {
  top?: number;
  focusId?: string;
  eventId?: string;
  episodeId?: string;
}

function findTarget(viewport: TimelineViewportResponse, target: ReviewTarget) {
  const {eventId, episodeId, focusId} = target;
  if (eventId) {
    const manual = document.getElementById(`manual-${eventId}`);
    if (manual) return manual;
    if (viewport.viewport.scale === 'hour') return document.getElementById(`hour-${eventId}`);
  }
  if (eventId || episodeId) {
    const cluster = viewport.clusters.find(row => eventId
      ? row.source_event_ids?.includes(eventId) || row.representative_event_ids?.includes(eventId)
        || row.experiences?.some(item => item.event_id === eventId)
      : row.episode_id === episodeId);
    return cluster ? document.getElementById(`scene-${cluster.block_id}`) : null;
  }
  return focusId ? document.getElementById(focusId) : null;
}

/** Resolve the current authorized row after both the viewport and manual notes arrive. */
export function useReviewFocus({viewport, scrollRef, origin, entriesReady}: {
  viewport: TimelineViewportResponse | null;
  scrollRef: RefObject<HTMLDivElement>;
  origin?: CalendarReturn;
  entriesReady: boolean;
}) {
  const [unavailable, setUnavailable] = useState(false);
  const [pending, setPending] = useState<ReviewTarget | null>(() => {
    if (!origin) return null;
    const detail = origin.scale === 'day' || origin.scale === 'hour';
    return {top: origin.scrollTop, focusId: origin.focusId,
      eventId: detail ? origin.eventId : undefined, episodeId: detail ? origin.episodeId : undefined};
  });
  const restore = useCallback((target: ReviewTarget) => {
    setUnavailable(false);
    setPending(target);
  }, []);
  useEffect(() => {
    if (!viewport || !pending || (pending.eventId && !entriesReady)) return;
    const panel = scrollRef.current;
    const lifetime = new AbortController();
    let watcher: MutationObserver | undefined;
    let timeout: ReturnType<typeof setTimeout> | undefined;
    const finish = () => {
      watcher?.disconnect();
      clearTimeout(timeout);
      lifetime.abort();
    };
    const done = () => {
      finish();
      setPending(null);
    };
    const frame = requestAnimationFrame(() => {
      const place = (trigger: HTMLElement | null) => {
        if (panel) panel.scrollTop = pending.top ?? 0;
        if (pending.eventId || pending.episodeId) setUnavailable(!trigger);
        (trigger ?? document.getElementById('timeline-review-date'))?.focus({preventScroll: true});
        trigger?.scrollIntoView?.({block:'nearest'});
        done();
      };
      const trigger = findTarget(viewport, pending);
      if (trigger || !panel || !pending.focusId?.startsWith('review-')) {
        place(trigger);
        return;
      }
      // Comparisons and highlights can arrive after the calendar. Never take
      // focus back once the reader starts interacting with the new page.
      watcher = new MutationObserver(() => {
        const ready = findTarget(viewport, pending);
        if (ready) place(ready);
      });
      watcher.observe(panel, {childList:true, subtree:true});
      for (const event of ['keydown','pointerdown','wheel','touchstart']) {
        window.addEventListener(event, done, {signal:lifetime.signal, passive:true});
      }
      timeout = setTimeout(() => place(null), 2000);
    });
    return () => {
      cancelAnimationFrame(frame);
      finish();
    };
  }, [viewport, pending, entriesReady, scrollRef]);
  return {restore, unavailable};
}
