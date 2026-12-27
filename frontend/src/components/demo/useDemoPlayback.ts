import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useReducedMotion } from 'framer-motion';
import type { DemoPrompt, DemoState } from '@/runtime/demo/contracts';
import { availableQuestions, type ChatProps } from './StoryChoices';

export const QUESTION_TYPING_MS = 2200;
const SEND_MS = QUESTION_TYPING_MS + 200;
const REPLY_PAUSE_MS = 1000;

type Playback = {
  prompt: DemoPrompt;
  intro: boolean;
  before: DemoState['transcript'];
  phase: 'typing' | 'sent' | 'streaming' | 'done';
};

/** Only presentation is timed. A skipped or interrupted scene never reissues a write. */
export function useDemoPlayback(visit: ChatProps) {
  const { state, ask, busy, opening, startOpening = ask, requestedId, storyId } = visit;
  const reduced = useReducedMotion();
  const [first] = useState(() => {
    const story = state.stories.find(item => item.id === storyId);
    return opening && story && !busy && !requestedId ? availableQuestions(visit, story, [])[0] : undefined;
  });
  const started = useRef(false);
  const [playback, setPlayback] = useState<Playback | undefined>(() => {
    // A follow-up sent from Memory is already in flight when its chat opens.
    const story = state.stories.find(item => item.id === storyId);
    const prompt = first ?? state.prompts.find(item =>
      item.id === requestedId && story?.dialogues.includes(item.id));
    return prompt && { prompt, intro: !!first, before: state.transcript, phase: first ? 'typing' : 'sent' };
  });

  useLayoutEffect(() => {
    if (!first || started.current) return;
    started.current = true;
    startOpening(first.id);
  }, [startOpening, first]);

  const finish = useCallback(() => {
    setPlayback(current => current && { ...current, phase: 'done' });
  }, []);
  const prompt = playback?.prompt;
  const answered = prompt && state.transcript.some(turn => turn.id === prompt.id);
  // A reconciled state without the answer must release the prompt for a manual retry.
  const missing = playback && !answered && playback.before !== state.transcript;
  const playing = !!playback && playback.phase !== 'done' && !missing && !reduced;
  const delay = playback?.intro ? SEND_MS : 0;
  useEffect(() => {
    if (!playing) return;
    const advance = (phase: 'sent' | 'streaming') => {
      setPlayback(current => current && current.prompt === prompt && current.phase !== 'done'
        ? { ...current, phase } : current);
    };
    const sent = delay ? window.setTimeout(() => advance('sent'), delay) : undefined;
    const reply = window.setTimeout(() => advance('streaming'), delay + REPLY_PAUSE_MS);
    return () => {
      window.clearTimeout(sent);
      window.clearTimeout(reply);
    };
  }, [delay, playing, prompt]);

  function send(next: DemoPrompt) {
    if (busy || playing) return;
    setPlayback({ prompt: next, intro: false, before: state.transcript, phase: 'sent' });
    ask(next.id);
  }

  return {
    send, finish,
    active: playing ? playback : undefined,
    pending: busy && !answered && !missing ? prompt : undefined,
  };
}
