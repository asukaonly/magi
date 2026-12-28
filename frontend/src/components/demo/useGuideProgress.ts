import { useCallback, useEffect, useState } from 'react';
import type { DemoTurn } from '@/runtime/demo/contracts';

type Destination = 'trainDay' | 'bookshop' | 'sources';
export type MarkRead = (destination: Destination) => void;

export interface DemoGuide {
  visited: ReadonlySet<Destination>;
  hide: () => void;
  showPreference: () => void;
  showSources: () => void;
  finish: () => void;
  setupAction: { label: string; onClick: () => void };
}

/** Reading history lives for one workspace, independently of the back stack and hint visibility. */
export function useGuideProgress() {
  const [visited, setVisited] = useState<ReadonlySet<Destination>>(() => new Set());
  const markRead: MarkRead = useCallback(destination => {
    setVisited(previous => previous.has(destination) ? previous : new Set(previous).add(destination));
  }, []);
  return { visited, markRead };
}

/** Count the destination only after its content is available, including visits via the sidebar. */
export function useGuideDestination(markRead: MarkRead | undefined, destination: Destination | false) {
  useEffect(() => {
    if (destination) markRead?.(destination);
  }, [destination, markRead]);
}

export function chatHint(guide: DemoGuide | undefined, turns: readonly DemoTurn[]) {
  if (!guide || turns.at(-1)?.id === 'quiet') return;
  const seen = new Set(turns.map(turn => turn.id));
  if (seen.has('train') && !guide.visited.has('trainDay')) return turns.length === 1 ? 'song' : 'trainDay';
  if (seen.has('weekend') && !guide.visited.has('bookshop')) return 'bookshop';
  if ((seen.has('camp-again') || seen.has('reject')) && !guide.visited.has('sources')) return 'sources';
}
