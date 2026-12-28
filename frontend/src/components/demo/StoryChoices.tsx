import { useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronDown, CornerDownLeft } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { composerFrameClass } from '@/components/chat/chat-styles';
import type { DemoPrompt, DemoSource, DemoStory, DemoTurn } from '@/runtime/demo/contracts';
import { CampingReview } from './CampingReview';
import { GuideNote } from './GuideNote';
import { ReaderLink, TRAIN_DAY, TRAIN_TRACK } from './ReaderControls';
import type { chatHint } from './useGuideProgress';
import { originalIds } from './readerQueries';
import type { ReaderProps } from './visit';

export interface ChatProps extends ReaderProps {
  animateDraft?: boolean;
  opening?: boolean;
  startOpening?: (id: string) => void;
  requestedId?: string;
  storyId: string;
  goMemory: (id: string) => void;
  find: (query: string, source: DemoSource) => void;
}

/** Keep edition-specific navigation separate from both the answers and the send controls. */
function StoryLinks({ visit, turns, hint }: Pick<ChoicesProps, 'visit' | 'turns' | 'hint'>) {
  const { t } = useTranslation('demo');
  const { actions, decisions } = visit.state;
  const seen = new Set(turns.map(turn => turn.id));
  const plays = turns.find(turn => turn.id === 'count');
  return <div className="flex flex-wrap items-center gap-x-5 empty:hidden">
    {plays && decisions.tower === 'dismissed' &&
      <ReaderLink label={t('chat.originalSong')} onClick={() => visit.openEvidence(originalIds(plays))} />}
    {plays && (actions.tower?.length || decisions.tower === 'accepted') &&
      <ReaderLink label={t(decisions.tower ? 'chat.savedSong' : 'chat.group')} onClick={() => visit.goExperience('tower')} />}
    {(seen.has('blue') || seen.has('tenant')) &&
      <ReaderLink label={t('chat.cat')} onClick={() => visit.openThread('books', '0927-1516.a')} />}
    {seen.has('album-before') && !!actions.pin?.length &&
      <ReaderLink label={t('chat.continue')} onClick={() => visit.goExperience('pin')} />}
    {seen.has('album-after') &&
      <ReaderLink label={t('chat.updated')} onClick={() => visit.goExperience('atlas')} />}
    {seen.has('cup') && <ReaderLink label={t('chat.history')} onClick={() => visit.goMemory('cup')} />}
    {seen.has('gear') && <CampingReview visit={visit} inChat />}
    {seen.has('weekend') && hint !== 'bookshop' &&
      <ReaderLink label={t('chat.bookshop')} onClick={() => visit.goStory('seat')} />}
  </div>;
}

export function availableQuestions(visit: ChatProps, story: DemoStory, turns: DemoTurn[]) {
  const prompts = story.dialogues.flatMap(id => {
    const prompt = visit.state.prompts.find(item => item.id === id);
    return prompt && !turns.some(turn => turn.id === id) ? [prompt] : [];
  });
  // A chapter accepted directly from Experiences can unlock a new opening.
  const preferred = prompts.find(prompt => prompt.id === 'count' || prompt.id === 'quiet'
    || (prompt.id === 'album-after' && visit.state.decisions.pin === 'accepted'));
  if (preferred) return [preferred, ...prompts.filter(prompt => prompt !== preferred)];
  return prompts;
}

interface ChoicesProps {
  hint: ReturnType<typeof chatHint>;
  visit: ChatProps;
  story: DemoStory;
  turns: DemoTurn[];
  firstChoice: RefObject<HTMLButtonElement>;
  send: (prompt: DemoPrompt) => void;
  revisitingQuiet: boolean;
}

export function StoryChoices({ visit, story, turns, firstChoice, send, revisitingQuiet, hint }: ChoicesProps) {
  const { t } = useTranslation('demo');
  const [expanded, setExpanded] = useState(false);
  const prompts = availableQuestions(visit, story, turns);
  const waiting = !!visit.state.actions[story.branch ?? '']?.length;
  const wasWaiting = useRef(waiting);
  useLayoutEffect(() => {
    if (visit.busy) return;
    if (wasWaiting.current && !waiting) firstChoice.current?.focus();
    wasWaiting.current = waiting;
  }, [visit.busy, waiting, firstChoice]);

  const quiet = turns[turns.length - 1]?.id === 'quiet';
  if (quiet && (!revisitingQuiet || !prompts.length)) return null;
  if (!turns.length && !prompts.length) return null;
  const limit = quiet ? 0 : turns.length ? 2 : 1;
  const visible = expanded ? prompts : prompts.slice(0, limit);
  return <>
    {visit.guide && hint === 'trainDay' && <GuideNote guide={visit.guide} text={t('guide.train')} className="mb-3">
      <ReaderLink label={t('guide.revisitDay')} onClick={() => visit.goDay(TRAIN_DAY, TRAIN_TRACK)} />
    </GuideNote>}
    {visit.guide && hint === 'bookshop' && <GuideNote guide={visit.guide} text={t('guide.weekend')} className="mb-3">
      <ReaderLink label={t('guide.chair')} onClick={() => visit.goExperience('seat')} />
    </GuideNote>}
    {visit.guide && hint === 'sources' && <GuideNote guide={visit.guide}
      text={t('guide.corrected')} className="mb-3">
      <ReaderLink label={t('guide.sources')} onClick={visit.guide.showSources} />
    </GuideNote>}
    <div className={composerFrameClass}>
      <div className="space-y-1.5 px-4 py-3">
        {prompts.length > 0 && <div className="flex items-center justify-between text-xs text-muted-foreground">
          {visible.length > 0 && <span>{t('chat.choose')}</span>}
          {prompts.length > limit && <Button variant="ghost" size="xs" className="-mr-2"
            aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
            {t(expanded ? 'chat.less' : quiet ? 'chat.revisit' : 'chat.more')}
            <ChevronDown className={expanded ? 'size-3.5 rotate-180' : 'size-3.5'} />
          </Button>}
        </div>}
        {visible.length > 0 && <div className="flex flex-wrap gap-2">
          {visible.map((prompt, index) =>
            <Button ref={index === 0 ? firstChoice : undefined} variant="outline" size="sm"
              className="h-auto max-w-full whitespace-normal rounded-lg py-2 text-left text-[13px] font-normal leading-5"
              key={prompt.id} disabled={visit.busy} onClick={() => send(prompt)}>
              {prompt.user}<CornerDownLeft className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />
            </Button>)}
        </div>}
        {(!quiet || expanded) && <StoryLinks visit={visit} turns={turns} hint={hint} />}
        {!prompts.length && !waiting && <div className="flex flex-wrap items-center gap-x-5">
          <span className="text-xs text-muted-foreground">{t('chat.other')}</span>
          {visit.state.stories.filter(item => story.related.includes(item.id)).map(item =>
            <ReaderLink key={item.id} label={item.short} onClick={() => visit.goStory(item.id)} />)}
        </div>}
      </div>
    </div>
  </>;
}
