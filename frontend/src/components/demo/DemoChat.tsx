import { useId, useRef, useState, type ReactNode, type Ref } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { demoAvatar } from '@/runtime/demo/companion';
import { MemoryDisclosure } from '@/components/chat/MemoryDisclosure';
import { assistantBodyClass, assistantNameClass, assistantTextClass, composerFrameClass, userBubbleClass, userTextClass } from '@/components/chat/chat-styles';
import type { DemoOriginal, DemoTurn } from '@/runtime/demo/contracts';
import { evidenceKey, originalIds } from './readerQueries';
import { answerAnchor, useConversationScroll } from './useConversationScroll';
import { useDemoPlayback } from './useDemoPlayback';
import { OpeningDraft } from './OpeningDraft';
import { RecordRow } from './RecordRow';
import { SongSources } from './SongSources';
import { ReaderLink, ReaderStatus, TRAIN_DAY, TRAIN_TRACK } from './ReaderControls';
import type { ReaderProps } from './visit';
import { StoryChoices, type ChatProps } from './StoryChoices';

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

function TurnEvidence({ visit, turn }: { visit: ChatProps; turn: DemoTurn }) {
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

  return <div className="mt-2 flex flex-col text-xs">
    <MemoryDisclosure count={ids.length} detailId={detailId} expanded={expanded} onToggle={toggleRecords} />
    {expanded && <div id={detailId} className="mt-1">
      <InlineRecords visit={visit} ids={ids}>
        {records => turn.id === 'train' && <div className="flex flex-wrap items-baseline gap-x-4 pl-2">
          <ReaderLink anchor="train-day" label={t('chat.trainDay')} onClick={() => visit.goDay(TRAIN_DAY, TRAIN_TRACK)} />
          <ReaderLink anchor="train-search" label={t('chat.song')} onClick={() => visit.find('花の塔', 'music')} />
          <SongSources records={records} counts={visit.state.edition.sources} />
        </div>}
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

function Turn({ visit, turn, answerRef, firstPart }: {
  visit: ChatProps; turn: DemoTurn; answerRef?: Ref<HTMLDivElement>; firstPart: boolean;
}) {
  const { t } = useTranslation('demo');
  return <article className="mb-7">
    <Question text={turn.user} />
    <div className="flex items-start gap-3.5">
      <img src={demoAvatar} alt="" className="size-7 shrink-0" />
      <div className="min-w-0 flex-1">
        <div className="mb-1 flex items-center"><span className={assistantNameClass}>{t('cast.assistant')}</span></div>
        <div className={assistantBodyClass}>
          <div ref={answerRef} data-reader-anchor={answerAnchor(turn.id)} tabIndex={-1} className="space-y-2 outline-none">
            {(firstPart ? turn.parts.slice(0, 1) : turn.parts).map((part, index) =>
              <p key={index} className={assistantTextClass}>{part.text}</p>)}
          </div>
          {!firstPart && <TurnEvidence visit={visit} turn={turn} />}
        </div>
      </div>
    </div>
  </article>;
}

export function DemoChat(visit: ChatProps) {
  const { state, storyId, opening = false } = visit;
  const { t } = useTranslation('demo');
  const story = state.stories.find(item => item.id === storyId) ?? state.stories[0];
  const { active, pending, send, skip } = useDemoPlayback(visit, opening);
  const typing = active?.phase === 'typing';
  const waiting = active && active.phase !== 'firstPart' ? active.prompt : pending;
  const turns = state.transcript.filter(turn => story.dialogues.includes(turn.id) && turn.id !== waiting?.id);
  const latest = turns[turns.length - 1];
  const [revisitingQuiet] = useState(() => latest?.id === 'quiet');
  const firstPrompt = useRef<HTMLButtonElement>(null);
  const { viewport, content, reply } = useConversationScroll(latest?.id, firstPrompt, visit.position, opening);
  const showIntro = !latest && !waiting && !visit.busy;

  return <>
    <div ref={viewport} className="min-h-0 flex-1 overflow-y-auto px-4">
      <div ref={content} className="mx-auto flex min-h-full w-full max-w-[760px] flex-col px-2 py-6">
        {showIntro && <div className="my-auto space-y-3">
          <h1 className="text-xl font-medium">{story.short}</h1>
          {story.id === 'rest'
            ? <InlineRecords visit={visit} ids={['1219-1838']} />
            : <p className="text-sm leading-6 text-muted-foreground">{story.hook}</p>}
        </div>}
        <div aria-live="polite" aria-busy={!!active || !!pending}>
          {turns.map(turn => <Turn key={turn.id} visit={visit} turn={turn}
            firstPart={active?.prompt.id === turn.id} answerRef={turn === latest ? reply : undefined} />)}
          {waiting && !typing && <Question text={waiting.user} />}
        </div>
      </div>
    </div>
    <footer className="max-h-[38%] shrink-0 overflow-y-auto px-4 pb-4">
      <div className="mx-auto w-full max-w-[760px] px-2">
        {active?.prompt.id === 'train'
          ? <OpeningDraft text={typing ? active.prompt.user : undefined} skip={skip} />
          : waiting
            ? <div className={composerFrameClass}>
                <p role="status" className="min-h-24 px-4 py-3 text-sm text-muted-foreground">{t('chat.replying')}</p>
              </div>
            : <StoryChoices key={latest?.id} visit={visit} story={story} turns={turns}
                firstChoice={firstPrompt} send={send} revisitingQuiet={revisitingQuiet} />}
      </div>
    </footer>
  </>;
}
