import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { assistantTextClass, composerFrameClass } from '@/components/chat/chat-styles';
import type { DemoTurn } from '@/runtime/demo/contracts';
import { QUICK_DRAFT_MS } from './useDemoPlayback';

/** Keep partial text out of the transcript and the screen reader's live region. */
export function TypedQuestion({ text, duration = 2200 }: { text: string; duration?: number }) {
  return <Draft key={text} text={text} duration={duration} />;
}

function Draft({ text, duration }: { text: string; duration: number }) {
  const [length, setLength] = useState(1);
  const characters = Array.from(text);
  useEffect(() => {
    const start = performance.now();
    const timer = window.setInterval(() => {
      const progress = Math.min(1, (performance.now() - start) / duration);
      setLength(Math.ceil(progress * characters.length));
      if (progress === 1) window.clearInterval(timer);
    }, 40);
    return () => window.clearInterval(timer);
  }, [characters.length, duration]);

  return <p aria-hidden className="text-[15px] leading-7">
    {characters.slice(0, length).join('')}{length < characters.length && <span className="ml-0.5 border-r-2 border-primary" />}
  </p>;
}

/** Reveal short phrases with extra reading time at commas, sentences and paragraph breaks. */
export function StreamingReply({ turn, finish }: { turn: DemoTurn; finish: () => void }) {
  const [lines, setLines] = useState<string[]>([]);
  useEffect(() => {
    const timers: number[] = [];
    let at = 0;
    for (const [index, part] of turn.parts.entries()) {
      if (index) at += 220;
      for (const chunk of part.text.match(/[^。，、！？；：]{1,3}[。，、！？；：]?|./gsu) ?? []) {
        timers.push(window.setTimeout(() => {
          setLines(current => {
            const next = [...current];
            next[index] = (next[index] ?? '') + chunk;
            return next;
          });
        }, at));
        at += 36 * chunk.length + (/[。！？]$/u.test(chunk) ? 150 : /[，、；：]$/u.test(chunk) ? 90 : 0);
      }
    }
    timers.push(window.setTimeout(finish, at));
    return () => timers.forEach(timer => window.clearTimeout(timer));
  }, [turn, finish]);
  return lines.map((text, index) => <p key={index} className={assistantTextClass}>{text}</p>);
}

export function PlaybackFooter({ text, intro, skip }: { text?: string; intro: boolean; skip?: () => void }) {
  const { t } = useTranslation('demo');
  const button = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    if (!intro && document.activeElement === document.body) button.current?.focus({ preventScroll: true });
  }, [intro]);
  return <div className={composerFrameClass}>
    <div className="flex min-h-24 flex-col justify-between gap-2 px-4 py-3">
      {text && <TypedQuestion text={text} duration={QUICK_DRAFT_MS} />}
      <div className="mt-auto flex items-center justify-end text-xs text-muted-foreground">
        {!text && <span role="status" className="mr-auto">{t('chat.replying')}</span>}
        {skip && <Button ref={button} size="xs" variant="ghost" onClick={skip}>
          {t(intro ? 'chat.skip' : 'chat.showReply')}
        </Button>}
      </div>
    </div>
  </div>;
}
