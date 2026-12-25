import { useLayoutEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowRight, ChevronDown, CornerDownLeft } from 'lucide-react';
import { Button } from '@/components/ui/button';
import type { DemoPrompt, DemoSource, DemoStory } from '@/runtime/demo/contracts';
import { CampingReview } from './CampingReview';
import { ReaderLink, TRAIN_DAY, TRAIN_TRACK } from './ReaderControls';
import type { ReaderProps } from './visit';

export interface ChatProps extends ReaderProps {
  storyId: string;
  goMemory: (id: string) => void;
  find: (query: string, source: DemoSource) => void;
}

/** Story-specific paths stay out of the transcript renderer and shared reader controls. */
export function TurnLinks({ visit, id, ids }: { visit: ChatProps; id: string; ids: string[] }) {
  const { t } = useTranslation('demo');
  const { actions, decisions } = visit.state;
  switch (id) {
    case 'train':
      return <div className="mt-3 flex flex-wrap items-center gap-3">
        <Button data-reader-anchor="train-day" size="sm" onClick={() => visit.goDay(TRAIN_DAY, TRAIN_TRACK)}>
          {t('chat.trainDay')}<ArrowRight className="size-4" />
        </Button>
        <ReaderLink label={t('chat.song')} onClick={() => visit.find('花の塔', 'music')} />
      </div>;
    case 'count':
      if (decisions.tower === 'dismissed') {
        return <ReaderLink label={t('chat.originalSong')} onClick={() => visit.openEvidence(ids)} />;
      }
      if (!actions.tower && decisions.tower !== 'accepted') return null;
      return <ReaderLink label={t(decisions.tower ? 'chat.savedSong' : 'chat.group')} onClick={() => visit.goExperience('tower')} />;
    case 'blue':
    case 'tenant':
      if (id === 'blue' && visit.state.transcript.some(turn => turn.id === 'tenant')) return null;
      return <ReaderLink label={t('chat.cat')} onClick={() => visit.openThread('books', '0927-1516.a')} />;
    case 'album-before':
      return actions.pin && <ReaderLink label={t('chat.continue')} onClick={() => visit.goExperience('pin')} />;
    case 'album-after':
      return <ReaderLink label={t('chat.updated')} onClick={() => visit.goExperience('atlas')} />;
    case 'cup':
      return <ReaderLink label={t('chat.history')} onClick={() => visit.goMemory('cup')} />;
    case 'gear':
      return <CampingReview visit={visit} inChat />;
    default:
      return null;
  }
}

export function FollowUps({ visit, latest, story, prompts, revisitingQuiet }: {
  visit: ChatProps; latest?: string; story: DemoStory; prompts: DemoPrompt[]; revisitingQuiet: boolean;
}) {
  const { t } = useTranslation('demo');
  const [expanded, setExpanded] = useState(false);
  const waiting = !!visit.state.actions[story.branch ?? '']?.length;
  const wasWaiting = useRef(waiting);
  const firstChoice = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    if (visit.busy) return;
    if (wasWaiting.current && !waiting) firstChoice.current?.focus();
    wasWaiting.current = waiting;
  }, [visit.busy, waiting]);
  const quiet = latest === 'quiet';
  if (quiet && (!revisitingQuiet || !prompts.length)) return null;
  const disclosure = (latest === 'train' || quiet) && prompts.length > 0;
  const related = !prompts.length && !visit.state.actions[story.branch ?? '']
    ? visit.state.stories.filter(item => story.related.includes(item.id)) : [];
  const showChoices = latest && (prompts.length > 0 || related.length > 0);
  return <footer className="mx-auto max-h-[36%] w-full max-w-3xl shrink-0 overflow-y-auto px-6 pb-4">
    {showChoices && <div className="mb-2 flex flex-wrap items-center gap-2 border-t border-border/70 pt-2">
      {disclosure && <Button variant="ghost" size="sm" className="-ml-2 text-muted-foreground"
        aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
        {t(quiet ? 'chat.revisit' : 'chat.more')}<ChevronDown className={expanded ? 'size-4 rotate-180' : 'size-4'} />
      </Button>}
      {(!disclosure || expanded) && prompts.map((prompt, index) =>
        <Button ref={index === 0 ? firstChoice : undefined} variant="outline" size="sm" className="h-auto whitespace-normal rounded-lg py-2 text-left text-[13px]" key={prompt.id}
          disabled={visit.busy} onClick={() => visit.ask(prompt.id)}>
          <CornerDownLeft className="size-3.5 shrink-0 text-muted-foreground" />{prompt.user}
        </Button>)}
      {latest === 'weekend' && <ReaderLink label={t('chat.bookshop')} onClick={() => visit.goStory('seat')} />}
      {related.map(item => <ReaderLink key={item.id} label={item.short} onClick={() => visit.goStory(item.id)} />)}
    </div>}
    <p className="text-xs leading-5 text-muted-foreground">{t('chat.scripted')}</p>
  </footer>;
}
