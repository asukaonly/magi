import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { ChevronLeft, ChevronRight, Pause, Play } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { IconActionButton } from '@/components/ui/icon-action-button';
import { cn } from '@/lib/utils';
import type { DemoClient } from '@/runtime/demo/client';
import { ReaderStatus } from '../ReaderControls';
import { chapters, duration, readScenes } from './chapters';
import { StoryScene } from './StoryScenes';
import { useStoryClock } from './useStoryClock';
import './story.css';

type Clock = ReturnType<typeof useStoryClock>;

function StoryControls({ clock, skip, replay }: { clock: Clock; skip: () => void; replay: boolean }) {
  const { t } = useTranslation('demo');
  const { paused, index, running, seek, toggle } = clock;
  return <footer className="mx-auto w-full max-w-[840px] shrink-0 px-4 pb-4 sm:px-10 sm:pb-7">
    <div className="flex gap-1" role="group" aria-label={t('intro.index')}>
      {chapters.map((chapter, n) => <button type="button" key={chapter.id}
        className="group flex h-7 flex-1 items-center rounded-sm focus-visible:outline-ring"
        title={t(`intro.scenes.${chapter.id}`)} aria-label={t(`intro.scenes.${chapter.id}`)}
        aria-current={index === n ? 'step' : undefined} onClick={() => seek(n)}>
        <span className={cn('h-[3px] w-full overflow-hidden rounded-sm bg-border/70 group-hover:bg-foreground/40',
          n < index && 'bg-muted-foreground/70')}>
          {n === index && <span key={clock.replay} className="demo-story-progress block size-full origin-left bg-primary"
            style={{ animationDuration: duration(chapter) + 'ms', animationPlayState: running ? 'running' : 'paused' }} />}
        </span>
      </button>)}
    </div>
    <div className="flex items-center gap-1">
      <IconActionButton variant="ghost" label={t('intro.back')} disabled={index === 0}
        icon={<ChevronLeft size={17} />} onClick={() => seek(index - 1)} />
      <Button variant="ghost" size="sm" onClick={toggle}>
        {paused ? <Play size={15} /> : <Pause size={15} />}{t(paused ? 'intro.play' : 'intro.pause')}
      </Button>
      <IconActionButton variant="ghost" label={t(index === chapters.length - 1 ? (replay ? 'intro.endReplay' : 'intro.today') : 'intro.next')}
        icon={<ChevronRight size={17} />} onClick={() => seek(index + 1)} />
      <span className="ml-1 text-xs tabular-nums text-muted-foreground">{index + 1} / {chapters.length}</span>
      <span role="status" className="ml-3 hidden text-xs text-muted-foreground sm:block">
        {paused && t('intro.paused')}
      </span>
      <Button variant="ghost" size="sm" className="ml-auto text-[13px]" onClick={skip}>
        {t(replay ? 'intro.return' : 'intro.skip')}
      </Button>
    </div>
  </footer>;
}

export function OpeningStory({ client, revision, suspended, onFinish, replay = false, playerRef }: {
  client: DemoClient; revision: string; suspended: boolean; onFinish: (animateDraft: boolean) => void;
  replay?: boolean; playerRef?: RefObject<HTMLElement>;
}) {
  const { t } = useTranslation('demo');
  const [preload, setPreload] = useState(false);
  const viewport = useRef<HTMLDivElement>(null);
  const story = useQuery({
    queryKey: ['demo', revision, 'opening'],
    queryFn: ({ signal }) => readScenes(client, signal),
    enabled: preload,
    retry: false,
  });
  const finish = useCallback(() => onFinish(true), [onFinish]);
  const clock = useStoryClock(!!story.data, suspended, finish);
  const { index, chapter, beat } = clock;
  const localPlayer = useRef<HTMLElement>(null);
  const player = playerRef ?? localPlayer;
  const Stage = replay ? 'section' : 'main';
  useEffect(() => {
    // The replay dialog moves focus to its first tab stop after the menu closes.
    if (!replay && document.activeElement === document.body) player.current?.focus({ preventScroll: true });
  }, [player, replay]);
  useEffect(() => {
    // Don't start any additional reads for someone who skips the cover.
    if (preload) return;
    if (index > 0) { setPreload(true); return; }
    const timer = window.setTimeout(() => setPreload(true), 1100);
    return () => window.clearTimeout(timer);
  }, [index, preload]);
  useEffect(() => {
    if (viewport.current) viewport.current.scrollTop = 0;
  }, [index, clock.replay]);

  return <Stage ref={player} tabIndex={replay ? 0 : -1} className="flex min-h-0 min-w-0 flex-1 flex-col outline-none"
    aria-label={t('intro.index')} aria-keyshortcuts="Space ArrowLeft ArrowRight"
    onClick={event => {
      // Pointer clicks return keyboard control to the scene. Keyboard activation
      // keeps focus on the chosen button for repeated use.
      if (suspended || !(event.target instanceof Element)) return;
      if (viewport.current?.contains(event.target)) {
        if (event.target.closest('button, a, input, [role="button"]') || window.getSelection()?.isCollapsed === false) return;
        if (index === 0 || story.data) clock.toggle();
      } else if (!event.detail) return;
      player.current?.focus({ preventScroll: true });
    }}
    onKeyDown={event => {
      if (suspended || event.altKey || event.ctrlKey || event.metaKey) return;
      if (event.key === ' ' && (event.currentTarget === event.target || viewport.current === event.target)) {
        event.preventDefault();
        if (!event.repeat) clock.toggle();
      }
      if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
        event.preventDefault();
        clock.seek(index + (event.key === 'ArrowRight' ? 1 : -1));
      }
    }}>
    <div ref={viewport} className="flex min-h-0 flex-1 flex-col overflow-y-auto" aria-live="polite">
      {index === 0 || story.data
        ? <StoryScene key={chapter.id + '-' + clock.replay} chapter={chapter} beat={beat} scenes={story.data} />
        : <div className="m-auto"><ReaderStatus query={story} /></div>}
    </div>
    <StoryControls clock={clock} skip={() => onFinish(false)} replay={replay} />
  </Stage>;
}
