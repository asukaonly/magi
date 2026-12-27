import { useLayoutEffect, useRef } from 'react';

export interface ReadingPosition {
  top?: number;
  anchor?: string;
  expandedDetails?: Record<string, boolean>;
  expandedTurns?: Record<string, boolean>;
}

/** Each history entry owns its place. Wait for its content before restoring the scroll offset. */
export function useReadingPosition(position?: ReadingPosition, ready = true) {
  const viewport = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const frame = viewport.current;
    if (!frame || !position || !ready) return;
    frame.scrollTop = position.top ?? 0;
    if (position.anchor) {
      const links = frame.querySelectorAll<HTMLElement>('[data-reader-anchor]');
      const target = Array.from(links).find(link => link.dataset.readerAnchor === position.anchor);
      target?.focus({ preventScroll: true });
      if (position.top === undefined) target?.scrollIntoView?.({ block: 'nearest' });
    }
    const remember = (event: Event) => {
      if (event.target instanceof Element) {
        position.anchor = event.target.closest<HTMLElement>('[data-reader-anchor]')?.dataset.readerAnchor;
      }
    };
    frame.addEventListener('focusin', remember);
    frame.addEventListener('click', remember, true);
    return () => {
      position.top = frame.scrollTop;
      frame.removeEventListener('focusin', remember);
      frame.removeEventListener('click', remember, true);
    };
  }, [position, ready]);
  return viewport;
}
