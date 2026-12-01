import React, { useEffect, useLayoutEffect, useRef } from 'react';
import { useChatSessionLifecycle } from '@/hooks/useChatSessionLifecycle';
import type { ChatTimelineMessage } from '@/domain/chat/state';

type ViewportOptions = Pick<ReturnType<typeof useChatSessionLifecycle>, 'loadingOlderHistory' | 'loadOlderHistory'> & {
  currentSessionId: string | null;
  messages: ChatTimelineMessage[];
  waitingForReply: boolean;
  inputValue: string;
  historyScrollAnchorRef: React.MutableRefObject<{ sessionId: string | null; row: HTMLElement; offset: number } | null>;
  wasAtTimelineBottomRef: React.MutableRefObject<boolean>;
};

export function useChatHistoryViewport({
  currentSessionId, messages, waitingForReply, inputValue,
  historyScrollAnchorRef, wasAtTimelineBottomRef, loadingOlderHistory, loadOlderHistory,
}: ViewportOptions) {
  const timelineScrollRef = useRef<HTMLDivElement>(null);
  const timelineContentRef = useRef<HTMLDivElement>(null);
  const lastTimelineScrollKeyRef = useRef<string | null>(null);
  const lastMessage = messages.length > 0 ? messages[messages.length - 1] : null;
  const lastReasoningFootprint = (lastMessage?.reasoning || [])
    .map((item) => `${item.source}:${item.content.length}`)
    .join('|');
  const lastToolFootprint = (lastMessage?.toolCalls || [])
    .map((item) => `${item.toolCallId || ''}:${item.status}:${item.toolArgsText?.length || 0}`)
    .join('|');
  const timelineScrollKey = [
    currentSessionId || 'none',
    messages.length,
    lastMessage?.id || 'empty',
    lastMessage?.messageId || '',
    lastMessage?.messageKind || '',
    lastMessage?.role || '',
    lastMessage?.kind || '',
    lastMessage?.content?.length || 0,
    lastMessage?.streaming ? 'streaming' : 'settled',
    waitingForReply ? 'waiting' : 'ready',
    lastReasoningFootprint,
    lastToolFootprint,
  ].join('::');

  const previousScrollSessionRef = useRef(currentSessionId);
  const handleLoadOlderHistory = React.useCallback(async () => {
    if (loadingOlderHistory) return;
    const timeline = timelineScrollRef.current;
    if (timeline) {
      const viewport = timeline.getBoundingClientRect();
      const row = Array.from(timeline.querySelectorAll<HTMLElement>('[data-chat-history-row]'))
        .find((element) => {
          const bounds = element.getBoundingClientRect();
          return bounds.bottom > viewport.top && bounds.top < viewport.bottom;
        });
      historyScrollAnchorRef.current = row
        ? { sessionId: currentSessionId, row, offset: row.getBoundingClientRect().top - viewport.top }
        : null;
      wasAtTimelineBottomRef.current = false;
    }
    await loadOlderHistory();
  }, [historyScrollAnchorRef, wasAtTimelineBottomRef, currentSessionId, loadingOlderHistory, loadOlderHistory]);

  useLayoutEffect(() => {
    const anchor = historyScrollAnchorRef.current;
    if (anchor?.sessionId !== currentSessionId) historyScrollAnchorRef.current = null;
    if (!anchor || anchor.sessionId !== currentSessionId || loadingOlderHistory) return;
    const timeline = timelineScrollRef.current;
    historyScrollAnchorRef.current = null;
    if (timeline?.contains(anchor.row)) {
      // Follow the visible row, independent of replies growing below it.
      const offset = anchor.row.getBoundingClientRect().top - timeline.getBoundingClientRect().top;
      timeline.scrollTop += offset - anchor.offset;
    }
  }, [historyScrollAnchorRef, currentSessionId, loadingOlderHistory, messages]);

  useEffect(() => {
    const timeline = timelineScrollRef.current;
    if (!timeline) return;
    const STICKY_THRESHOLD = 32;
    const updateStickiness = () => {
      const distanceFromBottom = timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight;
      wasAtTimelineBottomRef.current = distanceFromBottom <= STICKY_THRESHOLD;
    };
    updateStickiness();
    const handleScroll = () => {
      historyScrollAnchorRef.current = null;
      updateStickiness();
    };
    timeline.addEventListener('scroll', handleScroll, { passive: true });
    return () => {
      timeline.removeEventListener('scroll', handleScroll);
    };
  }, [historyScrollAnchorRef, wasAtTimelineBottomRef]);

  useLayoutEffect(() => {
    if (lastTimelineScrollKeyRef.current === timelineScrollKey) {
      return;
    }
    lastTimelineScrollKeyRef.current = timelineScrollKey;
    const sessionChanged = previousScrollSessionRef.current !== currentSessionId;
    previousScrollSessionRef.current = currentSessionId;
    if (!sessionChanged && (!wasAtTimelineBottomRef.current || historyScrollAnchorRef.current)) return;
    const timeline = timelineScrollRef.current;
    if (!timeline) {
      return;
    }
    // Smooth scrolling emits intermediate positions that look like the reader scrolled away.
    timeline.scrollTop = timeline.scrollHeight;
    wasAtTimelineBottomRef.current = true;
  }, [historyScrollAnchorRef, wasAtTimelineBottomRef, currentSessionId, timelineScrollKey]);

  useEffect(() => {
    const timeline = timelineScrollRef.current;
    if (!timeline || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => {
      if (!wasAtTimelineBottomRef.current) return;
      timeline.scrollTop = timeline.scrollHeight;
    });
    observer.observe(timeline);
    if (timelineContentRef.current) observer.observe(timelineContentRef.current);
    return () => {
      observer.disconnect();
    };
  }, [wasAtTimelineBottomRef]);

  useLayoutEffect(() => {
    const timeline = timelineScrollRef.current;
    if (!timeline) return;
    if (!wasAtTimelineBottomRef.current) return;
    timeline.scrollTop = timeline.scrollHeight;
  }, [wasAtTimelineBottomRef, inputValue]);
  return { timelineScrollRef, timelineContentRef, handleLoadOlderHistory };
}
