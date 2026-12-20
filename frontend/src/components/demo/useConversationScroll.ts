import { useLayoutEffect, useRef, type RefObject } from 'react';

/** Follow a new answer through layout changes until the reader scrolls away. */
export function useConversationScroll(latest: string | undefined, firstPrompt: RefObject<HTMLButtonElement | null>) {
  const viewport = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const reply = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const frame = viewport.current;
    const body = content.current;
    if (!frame || !body) return;
    if (!latest) {
      firstPrompt.current?.focus({ preventScroll: true });
      return;
    }

    let following = true;
    function follow() {
      if (frame && following) frame.scrollTop = frame.scrollHeight;
    }
    function onScroll() {
      if (frame) following = frame.scrollHeight - frame.clientHeight - frame.scrollTop < 2;
    }
    reply.current?.focus({ preventScroll: true });
    follow();
    frame.addEventListener('scroll', onScroll);
    const observer = new ResizeObserver(follow);
    observer.observe(body);
    observer.observe(frame);
    return () => {
      observer.disconnect();
      frame.removeEventListener('scroll', onScroll);
    };
  }, [latest, firstPrompt]);

  return { viewport, content, reply };
}
