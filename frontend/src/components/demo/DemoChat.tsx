import { useRef, useState, type ReactNode, type Ref } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ArrowRight, ChevronDown, ChevronRight } from 'lucide-react';
import { demoAvatar } from '@/runtime/demo/companion';
import { Button } from '@/components/ui/button';
import type { DemoOriginal, DemoTurn } from '@/runtime/demo/contracts';
import { evidenceKey, originalIds } from './readerQueries';
import { answerAnchor, useConversationScroll } from './useConversationScroll';
import { RecordRow } from './RecordRow';
import { SongSources } from './SongSources';
import { ReaderStatus } from './ReaderControls';
import type { ReaderProps } from './visit';
import { FollowUps, TurnLinks, type ChatProps } from './StoryChoices';

function InlineRecords({ visit, ids, children }: {
  visit: ReaderProps; ids: string[]; children?: (records: DemoOriginal[]) => ReactNode;
}) {
  const records = useQuery({
    queryKey: evidenceKey(ids),
    queryFn: ({ signal }) => visit.client.evidence(ids, signal),
  });
  if (!records.data) return <ReaderStatus query={records} />;
  return <div className="border-l-2 border-border/70 pl-2">
    <div className="divide-y divide-border/50">
      {records.data.records.map(record =>
        <RecordRow key={record.id} compact showDay record={record} onClick={() => {
          if (record.source === 'chat') visit.openThread(record.thread, record.id);
          else visit.goDay(record.at.slice(0, 10), record.id);
        }} />)}
    </div>
    {children?.(records.data.records)}
  </div>;
}

function Turn({ visit, turn, answerRef }: {
  visit: ChatProps; turn: DemoTurn; answerRef?: Ref<HTMLDivElement>;
}) {
  const { t, i18n } = useTranslation('demo');
  const [expanded, setExpanded] = useState(() => visit.position?.expandedTurns?.[turn.id] ?? turn.id === 'train');
  function toggleRecords() {
    if (visit.position) {
      const choices = visit.position.expandedTurns ??= {};
      choices[turn.id] = !expanded;
    }
    setExpanded(!expanded);
  }
  const ids = originalIds(turn);

  return <article className="space-y-5">
    <p className="ml-auto w-fit max-w-[88%] rounded-2xl border border-[hsl(var(--chat-user-border))] bg-[hsl(var(--chat-user-background))] px-4 py-2.5 text-sm leading-6 text-[hsl(var(--chat-user-foreground))]">{turn.user}</p>
    <div className="flex items-start gap-3">
      <img src={demoAvatar(i18n.resolvedLanguage ?? i18n.language)} alt="" className="size-7 shrink-0" />
      <div className="min-w-0 flex-1">
        <p className="mb-1 text-xs font-medium leading-6 text-muted-foreground">{t('cast.assistant')}</p>
        <div ref={answerRef} data-reader-anchor={answerAnchor(turn.id)} tabIndex={-1} className="space-y-1.5 text-[15px] leading-7 outline-none">
          {turn.parts.map((part, index) => <p key={index}>{part.text}</p>)}
        </div>
        {ids.length > 0 && <div className="mt-1">
          <Button size="xs" variant="ghost" aria-expanded={expanded} onClick={toggleRecords} className="-ml-2 text-muted-foreground">
            {expanded ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
            {t('chat.basis', { count: ids.length })}
          </Button>
          {expanded && <InlineRecords visit={visit} ids={ids}>
            {records => turn.id === 'train' && <SongSources records={records} counts={visit.state.edition.sources} />}
          </InlineRecords>}
        </div>}
        <TurnLinks visit={visit} id={turn.id} ids={ids} />
      </div>
    </div>
  </article>;
}

export function DemoChat(visit: ChatProps) {
  const { t } = useTranslation('demo');
  const { state, storyId, busy, ask } = visit;
  const story = state.stories.find(item => item.id === storyId) ?? state.stories[0];
  const turns = state.transcript.filter(turn => story.dialogues.includes(turn.id));
  const latest = turns[turns.length - 1];
  const available = story.dialogues.flatMap(id => {
    const prompt = state.prompts.find(item => item.id === id);
    return prompt && !turns.some(turn => turn.id === id) ? [prompt] : [];
  });
  // A chapter accepted from Experiences can be the reader's first contact with this story.
  const updated = state.decisions.pin === 'accepted' && available.find(prompt => prompt.id === 'album-after');
  const opening = updated || available[0];
  const [revisitingQuiet] = useState(() => latest?.id === 'quiet');
  const firstPrompt = useRef<HTMLButtonElement>(null);
  const { viewport, content, reply } = useConversationScroll(latest?.id, firstPrompt, visit.position);
  const friday = story.id === 'rest';

  return <>
    <div ref={viewport} className="min-h-0 flex-1 overflow-y-auto">
      <div ref={content} className="mx-auto flex min-h-full w-full max-w-3xl flex-col px-6 py-6">
        {!latest && <div className="my-auto space-y-4 pb-6">
          <p className="text-sm text-muted-foreground">{t(friday ? 'chat.friday' : 'chat.scene')}</p>
          <h1 className="font-editorial text-3xl font-semibold leading-snug">{story.title}</h1>
          {story.id === 'sky' && <p className="text-[15px] leading-7">{t('chat.intro')}</p>}
          {friday && <InlineRecords visit={visit} ids={['1219-1838']} />}
          {!friday && <p className="text-[15px] leading-7">{story.hook}</p>}
          {opening && <div className="pt-4">
            <p className="mb-2 text-xs text-muted-foreground">{t('chat.choose')}</p>
            <Button ref={firstPrompt} variant="outline" disabled={busy} className="h-auto w-full justify-between gap-4 whitespace-normal rounded-xl px-4 py-4 text-left text-[15px] leading-6"
              onClick={() => ask(opening.id)}>
              {opening.user}<ArrowRight className="size-5 shrink-0 text-primary" />
            </Button>
          </div>}
        </div>}
        <div className="space-y-7" aria-live="polite">
          {turns.map(turn => <Turn key={turn.id} visit={visit} turn={turn} answerRef={turn === latest ? reply : undefined} />)}
        </div>
      </div>
    </div>
    <FollowUps key={latest?.id} visit={visit} latest={latest?.id} story={story}
      prompts={available} revisitingQuiet={revisitingQuiet} />
  </>;
}
