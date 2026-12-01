import { useEffect, useMemo, useState } from 'react';
import type { ChatTimelineMessage } from '@/domain/chat/state';
import {
  getNextRhythmPresentationAt,
  messagesReadyForPresentation,
} from '@/domain/chat/turn-completion';

export function useChatPresentationClock(storedMessages: ChatTimelineMessage[], currentSessionId: string | null) {
  const [presentationNowMs, setPresentationNowMs] = useState(() => Date.now());
  const nextRhythmPresentationAt = useMemo(
    () => getNextRhythmPresentationAt(storedMessages, presentationNowMs),
    [presentationNowMs, storedMessages],
  );
  const messages = useMemo(
    () => messagesReadyForPresentation(storedMessages, presentationNowMs),
    [presentationNowMs, storedMessages],
  );
  useEffect(() => {
    setPresentationNowMs(Date.now());
  }, [currentSessionId]);

  useEffect(() => {
    if (nextRhythmPresentationAt === null) {
      return;
    }
    const delayMs = Math.max(1, nextRhythmPresentationAt - Date.now() + 1);
    const timer = window.setTimeout(() => {
      setPresentationNowMs(Date.now());
    }, delayMs);
    return () => window.clearTimeout(timer);
  }, [nextRhythmPresentationAt]);
  return { messages, presentationNowMs };
}
