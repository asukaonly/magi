import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useReducedMotion } from 'framer-motion';
import type { DemoPrompt } from '@/runtime/demo/contracts';
import type { ReaderProps } from './visit';

type Playback = {
  prompt: DemoPrompt;
  phase: 'typing' | 'sent' | 'firstPart' | 'done';
};

const openingSteps = [[1500, 'sent'], [2080, 'firstPart'], [3000, 'done']] as const;
const replySteps = [[450, 'done']] as const;

/** Only presentation is timed. A skipped or interrupted scene never reissues a write. */
export function useDemoPlayback({ state, ask, busy }: ReaderProps, opening: boolean) {
  const reduced = useReducedMotion();
  const [first] = useState(() => opening ? state.prompts.find(item => item.id === 'train') : undefined);
  const started = useRef(false);
  const [playback, setPlayback] = useState<Playback | undefined>(() =>
    first ? { prompt: first, phase: reduced ? 'done' : 'typing' } : undefined);

  useLayoutEffect(() => {
    if (!first || started.current) return;
    started.current = true;
    ask(first.id);
  }, [ask, first]);

  const prompt = playback?.prompt;
  const playing = !!prompt && playback.phase !== 'done' && !reduced;
  useEffect(() => {
    if (!playing) return;
    const steps = prompt === first ? openingSteps : replySteps;
    const timers = steps.map(([delay, phase]) => window.setTimeout(() => {
      setPlayback(current => current?.prompt === prompt ? { prompt, phase } : current);
    }, delay));
    return () => timers.forEach(timer => window.clearTimeout(timer));
  }, [first, playing, prompt]);

  function send(next: DemoPrompt) {
    if (busy || playing) return;
    setPlayback({ prompt: next, phase: reduced ? 'done' : 'sent' });
    ask(next.id);
  }

  return {
    send,
    skip: () => setPlayback(current => current && { ...current, phase: 'done' }),
    active: playing ? playback : undefined,
    pending: busy && !state.transcript.some(turn => turn.id === prompt?.id) ? prompt : undefined,
  };
}
