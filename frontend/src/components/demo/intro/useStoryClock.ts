import { useEffect, useRef, useState } from 'react';
import { useReducedMotion } from 'framer-motion';
import { chapters, duration } from './chapters';

type Position = { index: number; beat: number | null; replay: number };

function useHidden() {
  const [hidden, setHidden] = useState(() => document.hidden);
  useEffect(() => {
    const change = () => setHidden(document.hidden);
    document.addEventListener('visibilitychange', change);
    return () => document.removeEventListener('visibilitychange', change);
  }, []);
  return hidden;
}

export function useStoryClock(ready: boolean, suspended: boolean, finish: () => void) {
  const reduced = !!useReducedMotion();
  const hidden = useHidden();
  const [paused, setPaused] = useState(reduced);
  const [position, setPosition] = useState<Position>({ index: 0, beat: 0, replay: 0 });
  const { index, beat, replay } = position;
  const chapter = chapters[index];
  const running = !hidden && !paused && !suspended && (index === 0 || ready);
  const elapsed = useRef({ position, spent: 0 });

  // A paused beat keeps its remaining reading time. There is never a queue of
  // outstanding scene transitions to flush after a dialog or a hidden window.
  useEffect(() => {
    if (!running) return;
    const start = performance.now();
    if (elapsed.current.position !== position) elapsed.current = { position, spent: 0 };
    const current = elapsed.current;
    const readingTime = beat === null ? duration(chapter) : chapter.beats[beat];
    const timer = window.setTimeout(() => {
      if (beat !== null && beat + 1 < chapter.beats.length) setPosition({ ...position, beat: beat + 1 });
      else if (index + 1 < chapters.length) setPosition({ ...position, index: index + 1, beat: 0 });
      else finish();
    }, Math.max(0, readingTime - current.spent));
    return () => {
      window.clearTimeout(timer);
      current.spent += performance.now() - start;
    };
  }, [running, chapter, beat, index, position, finish]);

  function seek(target: number) {
    if (target < 0) return;
    if (target >= chapters.length) return finish();
    // A page opened while paused stays fully visible for its entire reading time.
    setPosition({ index: target, beat: paused || reduced ? null : 0, replay: replay + 1 });
  }
  const visibleBeat = reduced || beat === null ? chapter.beats.length - 1 : beat;
  return { chapter, index, beat: visibleBeat, paused, running, replay, seek, toggle: () => setPaused(value => !value) };
}
