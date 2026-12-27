import { useLayoutEffect, useRef, type RefObject } from 'react';
import { useReadingPosition, type ReadingPosition } from './useReadingPosition';

export const answerAnchor = (id: string) => `reply-${id}`;

/** Follow replies only while reading at the end. History entries restore their own place. */
export function useConversationScroll(
  latest: string | undefined, firstPrompt: RefObject<HTMLButtonElement | null>, position?: ReadingPosition, opening = false,
) {
  const viewport = useReadingPosition(position);
  const content = useRef<HTMLDivElement>(null);
  const reply = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  const restoredReply = useRef(position?.top !== undefined || position?.anchor ? latest : undefined);

  useLayoutEffect(() => {
    const frame = viewport.current;
    const body = content.current;
    if (!frame || !body) return;

    const onScroll = () => {
      following.current = frame.scrollHeight - frame.clientHeight - frame.scrollTop < 2;
    };
    if (position?.top !== undefined || position?.anchor) onScroll();
    frame.addEventListener('scroll', onScroll);
    const observer = new ResizeObserver(() => {
      if (reply.current && following.current) frame.scrollTop = frame.scrollHeight;
    });
    observer.observe(body);
    observer.observe(frame);
    return () => {
      observer.disconnect();
      frame.removeEventListener('scroll', onScroll);
    };
  }, [viewport, position]);

  useLayoutEffect(() => {
    const frame = viewport.current;
    if (!frame) return;
    if (opening && (!latest || latest === 'train')) return;
    if (!latest) {
      firstPrompt.current?.focus({ preventScroll: true });
      return;
    }
    if (!following.current || latest === restoredReply.current) return;
    if (document.activeElement === document.body || frame.contains(document.activeElement)) {
      reply.current?.focus({ preventScroll: true });
    }
    frame.scrollTop = frame.scrollHeight;
  }, [latest, firstPrompt, viewport, opening]);

  return { viewport, content, reply };
}
