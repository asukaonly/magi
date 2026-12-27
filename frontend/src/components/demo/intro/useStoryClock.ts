import { useEffect, useRef, useState } from 'react';
import { useReducedMotion } from 'framer-motion';
import { chapters } from './chapters';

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
  const [position, setPosition] = useState({ index: 0, beat: 0 });
  const { index, beat } = position;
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
    const timer = window.setTimeout(() => {
      if (beat + 1 < chapter.beats.length) setPosition({ index, beat: beat + 1 });
      else if (index + 1 < chapters.length) setPosition({ index: index + 1, beat: 0 });
      else finish();
    }, Math.max(0, chapter.beats[beat] - current.spent));
    return () => {
      window.clearTimeout(timer);
      current.spent += performance.now() - start;
    };
  }, [running, chapter, beat, index, position, finish]);

  function seek(target: number) {
    if (target < 0) return;
    if (target >= chapters.length) return finish();
    // Manual reading always shows the complete page, even with no animation.
    setPosition({ index: target, beat: paused ? chapters[target].beats.length - 1 : 0 });
  }
  return { chapter, index, beat, paused, running, reduced, seek, toggle: () => setPaused(value => !value) };
}
