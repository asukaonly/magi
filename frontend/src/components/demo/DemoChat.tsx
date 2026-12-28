import { useId, useRef, useState, type ReactNode, type Ref } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { demoAvatar } from '@/runtime/demo/companion';
import { cn } from '@/lib/utils';
import { MemoryDisclosure } from '@/components/chat/MemoryDisclosure';
import { assistantBodyClass, assistantNameClass, assistantTextClass, userBubbleClass, userTextClass } from '@/components/chat/chat-styles';
import type { DemoOriginal, DemoTurn } from '@/runtime/demo/contracts';
import { evidenceKey, originalIds } from './readerQueries';
import { answerAnchor, useConversationScroll } from './useConversationScroll';
import { useDemoPlayback } from './useDemoPlayback';
import { PlaybackFooter, StreamingReply } from './DemoPlayback';
import { RecordRow } from './RecordRow';
import { SongSources } from './SongSources';
import { ReaderLink, ReaderStatus, TRAIN_DAY, TRAIN_TRACK } from './ReaderControls';
import type { ReaderProps } from './visit';
import { StoryChoices, type ChatProps } from './StoryChoices';
import { FirstQuestion, Today } from './intro/Today';
import { GuideNote } from './GuideNote';
import { chatHint } from './useGuideProgress';

function InlineRecords({ visit, ids, children }: {
  visit: ReaderProps; ids: string[]; children?: (records: DemoOriginal[]) => ReactNode;
}) {
  const records = useQuery({
    queryKey: evidenceKey(ids),
    queryFn: ({ signal }) => visit.client.evidence(ids, signal),
  });
  if (!records.data) return <ReaderStatus query={records} />;
  return <div className="border-l-2 border-primary/20 pl-2">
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

function TurnEvidence({ visit, turn, guide }: { visit: ChatProps; turn: DemoTurn; guide?: ReaderProps['guide'] }) {
  const { t } = useTranslation('demo');
  const detailId = useId();
  const [expanded, setExpanded] = useState(() => visit.position?.expandedTurns?.[turn.id] ?? false);
  const ids = originalIds(turn);
  if (!ids.length) return null;

  function toggleRecords() {
    if (visit.position) {
      const choices = visit.position.expandedTurns ??= {};
      choices[turn.id] = !expanded;
    }
    setExpanded(!expanded);
  }

  const disclosure = <MemoryDisclosure count={ids.length} detailId={detailId} expanded={expanded} onToggle={toggleRecords} />;
  const dayLink = <ReaderLink anchor="train-day" label={t('chat.trainDay')} onClick={() => visit.goDay(TRAIN_DAY, TRAIN_TRACK)} />;
  return <div className="mt-2 flex flex-col text-xs">
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
      <div className={cn(guide && !expanded && 'ml-1.5 rounded-md bg-accent pl-1.5 text-accent-foreground [&>button]:text-inherit')}>
        {disclosure}
      </div>
      {guide && !expanded && <GuideNote guide={guide} text={t('guide.song')} className="bg-transparent p-0 text-xs" />}
    </div>
    {expanded && <div id={detailId} className="mt-1">
      <InlineRecords visit={visit} ids={ids}>
        {records => turn.id === 'train' && <>
          <div className="flex flex-wrap items-baseline gap-x-4 pl-2">
            {!guide && dayLink}
            <ReaderLink anchor="train-search" label={t('chat.song')} onClick={() => visit.find('花の塔', 'music')} />
            <SongSources records={records} counts={visit.state.edition.sources} />
          </div>
          {guide && <GuideNote guide={guide} text={t('guide.toDay')} className="mt-2">{dayLink}</GuideNote>}
        </>}
      </InlineRecords>
    </div>}
  </div>;
}

function Question({ text }: { text: string }) {
  return <div className="mb-5 flex justify-end">
    <div className="max-w-[82%]">
      <div className={userBubbleClass}><p className={userTextClass}>{text}</p></div>
    </div>
  </div>;
}

function Turn({ visit, turn, answerRef, finish, guide }: {
  visit: ChatProps; turn: DemoTurn; answerRef?: Ref<HTMLDivElement>; finish?: () => void; guide?: ReaderProps['guide'];
}) {
  const { t } = useTranslation('demo');
  return <article aria-busy={finish ? true : undefined} className="mb-7">
    <Question text={turn.user} />
    <div className="flex items-start gap-3.5">
      <img src={demoAvatar} alt="" className="size-7 shrink-0" />
      <div className="min-w-0 flex-1">
        <div className="mb-1 flex items-center"><span className={assistantNameClass}>{t('cast.assistant')}</span></div>
        <div className={assistantBodyClass}>
          <div ref={answerRef} aria-hidden={!!finish} data-reader-anchor={answerAnchor(turn.id)}
            tabIndex={finish ? undefined : -1} className="space-y-2 outline-none">
            {finish ? <StreamingReply turn={turn} finish={finish} /> : turn.parts.map((part, index) =>
              <p key={index} className={assistantTextClass}>{part.text}</p>)}
          </div>
          {!finish && <TurnEvidence visit={visit} turn={turn} guide={guide} />}
        </div>
      </div>
    </div>
  </article>;
}

export function DemoChat(visit: ChatProps) {
  const { state, storyId } = visit;
  const story = state.stories.find(item => item.id === storyId) ?? state.stories[0];
  const { active, pending, send, finish } = useDemoPlayback(visit);
  const typing = active?.phase === 'typing';
  const waiting = active && active.phase !== 'streaming' ? active.prompt : pending;
  const turns = state.transcript.filter(turn => story.dialogues.includes(turn.id) && turn.id !== waiting?.id);
  const hint = chatHint(visit.guide, turns);
  const latest = turns[turns.length - 1];
  const draft = story.id === 'sky' && !latest && !active && !pending
    ? state.prompts.find(item => item.id === 'train') : undefined;
  const [revisitingQuiet] = useState(() => latest?.id === 'quiet');
  const firstPrompt = useRef<HTMLButtonElement>(null);
  const { viewport, content, reply } = useConversationScroll(latest?.id, firstPrompt, visit.position, !!active || !!pending);
  return <>
    <div ref={viewport} className="min-h-0 flex-1 overflow-y-auto px-4">
      <div ref={content} className="mx-auto flex min-h-full w-full max-w-[760px] flex-col px-2 py-6">
        {draft && <Today hook={story.hook} />}
        <div aria-live="polite" aria-busy={!!active || !!pending}>
          {turns.map(turn => <Turn key={turn.id} visit={visit} turn={turn} guide={hint === 'song' ? visit.guide : undefined}
            finish={active?.prompt.id === turn.id ? finish : undefined} answerRef={turn === latest ? reply : undefined} />)}
          {waiting && !typing && <Question text={waiting.user} />}
        </div>
      </div>
    </div>
    <footer className="max-h-[38%] shrink-0 overflow-y-auto px-4 pb-4">
      <div className="mx-auto w-full max-w-[760px] px-2">
        {draft ? <FirstQuestion prompt={draft} animate={!!visit.animateDraft} button={firstPrompt}
          busy={visit.busy} send={send} /> : active || pending
          ? <PlaybackFooter intro={!!active?.intro} text={typing ? active.prompt.user : undefined}
              skip={active ? finish : undefined} />
          : <StoryChoices key={latest?.id} visit={visit} story={story} turns={turns} hint={hint}
              firstChoice={firstPrompt} send={send} revisitingQuiet={revisitingQuiet} />}
      </div>
    </footer>
  </>;
}
