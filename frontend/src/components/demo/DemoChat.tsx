import { evidenceKey } from './readerQueries';
import { useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ArrowRight, ChevronDown, ChevronRight, CornerDownLeft } from 'lucide-react';
import magiMark from '@/assets/magi-mark.svg';
import { Button } from '@/components/ui/button';
import type { DemoSource, DemoTurn } from '@/runtime/demo/contracts';
import { useConversationScroll } from './useConversationScroll';
import { RecordRow } from './RecordRow';
import { ReaderLink, ReaderStatus, TRAIN_DAY, TRAIN_TRACK } from './ReaderControls';
import type { ReaderProps } from './visit';

interface ChatProps extends ReaderProps {
  storyId: string;
  ask: (id: string) => void;
  goMemory: (id: string) => void;
  find: (query: string, source: DemoSource) => void;
}

function InlineRecords({ visit, ids }: { visit: ReaderProps; ids: string[] }) {
  const records = useQuery({
    queryKey: evidenceKey(ids),
    queryFn: ({ signal }) => visit.client.evidence(ids, signal),
  });
  if (!records.data) return <ReaderStatus query={records} />;
  return <div className="divide-y divide-border/50 border-l-2 border-border/70 pl-2">
    {records.data.records.map(record =>
      <RecordRow key={record.id} showDay record={record} onClick={() => {
        if (record.source === 'chat') visit.openThread(record.thread, record.id);
        else visit.goDay(record.at.slice(0, 10), record.id);
      }} />)}
  </div>;
}

function Turn({ visit, turn }: { visit: ChatProps; turn: DemoTurn }) {
  const { t } = useTranslation('demo');
  const [expanded, setExpanded] = useState(turn.id === 'train');
  const ids = [...new Set(turn.parts.flatMap(part => part.refs ?? []))];

  return <article className="space-y-5">
    <p className="ml-auto w-fit max-w-[88%] rounded-2xl border border-[hsl(var(--chat-user-border))] bg-[hsl(var(--chat-user-background))] px-4 py-2.5 text-sm leading-6 text-[hsl(var(--chat-user-foreground))]">{turn.user}</p>
    <div className="flex items-start gap-3">
      <img src={magiMark} alt="" className="size-7 shrink-0" />
      <div className="min-w-0 flex-1">
        <p className="mb-1 text-xs font-medium leading-6 text-muted-foreground">{visit.state.edition.cast.assistant}</p>
        <div className="space-y-1.5 text-[15px] leading-7">
          {turn.parts.map((part, index) => <p key={index}>{part.text}</p>)}
        </div>
        {ids.length > 0 && <div className="mt-1">
          <Button size="xs" variant="ghost" aria-expanded={expanded} onClick={() => setExpanded(!expanded)} className="-ml-2 text-muted-foreground">
            {expanded ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
            {t('chat.basis', { count: ids.length })}
          </Button>
          {expanded && <InlineRecords visit={visit} ids={ids} />}
        </div>}
        {turn.id === 'train' && <div className="mt-3 flex flex-wrap items-center gap-3">
          <Button size="sm" variant="secondary" onClick={() => visit.goDay(TRAIN_DAY, TRAIN_TRACK)}>{t('chat.trainDay')}<ArrowRight className="size-4" /></Button>
          <ReaderLink label={t('chat.song')} onClick={() => visit.find('花の塔', 'music')} />
        </div>}
        {turn.id === 'count' && <ReaderLink label={t('chat.group')} onClick={() => visit.goExperience('tower')} />}
        {turn.id === 'album-before' && !visit.state.decisions.pin && <ReaderLink label={t('chat.continue')} onClick={() => visit.goExperience('pin')} />}
        {turn.id === 'album-after' && <ReaderLink label={t('chat.updated')} onClick={() => visit.goExperience('atlas')} />}
        {turn.id === 'cup' && <ReaderLink label={t('chat.history')} onClick={() => visit.goMemory('cup')} />}
        {turn.id === 'gear' && visit.state.actions.camp && <div className="mt-3 flex flex-wrap gap-2">
          {visit.state.actions.camp.map(action => <Button key={action.to} variant="outline" size="sm" disabled={visit.busy}
            onClick={() => visit.decide('camp', action.to)}>{action.title}</Button>)}
        </div>}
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
  const prompts = latest ? available : available.slice(0, 1);
  const firstPrompt = useRef<HTMLButtonElement>(null);
  const { viewport, content, reply } = useConversationScroll(latest?.id, firstPrompt);
  const quiet = latest?.id === 'quiet';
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
          {prompts[0] && <div className="pt-4">
            <p className="mb-2 text-xs text-muted-foreground">{t('chat.choose')}</p>
            <Button ref={firstPrompt} variant="outline" disabled={busy} className="h-auto w-full justify-between gap-4 whitespace-normal rounded-xl px-4 py-4 text-left text-[15px] leading-6"
              onClick={() => ask(prompts[0].id)}>
              {prompts[0].user}<ArrowRight className="size-5 shrink-0 text-primary" />
            </Button>
          </div>}
        </div>}
        <div ref={reply} tabIndex={-1} className="space-y-7 outline-none" aria-live="polite">
          {turns.map(turn => <Turn key={turn.id} visit={visit} turn={turn} />)}
        </div>
      </div>
    </div>
    {!quiet && <footer className="mx-auto max-h-[36%] w-full max-w-3xl shrink-0 overflow-y-auto px-6 pb-5">
      {latest && <div className="mb-3 flex flex-wrap items-center gap-2 border-t border-border/70 pt-3">
        {prompts.map(prompt =>
          <Button variant="outline" size="sm" className="h-auto whitespace-normal rounded-lg py-2 text-left text-[13px]" key={prompt.id}
            disabled={busy} onClick={() => ask(prompt.id)}>
            <CornerDownLeft className="size-3.5 shrink-0 text-muted-foreground" />{prompt.user}
          </Button>)}
        {!prompts.length && !state.actions[story.branch ?? ''] && state.stories.filter(item => story.related.includes(item.id)).map(item =>
          <ReaderLink key={item.id} label={item.short} onClick={() => visit.goStory(item.id)} />)}
      </div>}
      <p className="text-xs leading-5 text-muted-foreground">{t('chat.scripted')}</p>
    </footer>}
  </>;
}
