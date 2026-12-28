import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { parseISO } from 'date-fns';
import { BookOpen, Check } from 'lucide-react';
import { assistantNameClass, assistantTextClass, userBubbleClass, userTextClass } from '@/components/chat/chat-styles';
import { cn } from '@/lib/utils';
import { demoAvatar } from '@/runtime/demo/companion';
import { StoryPhoto } from '../DemoPhoto';
import { RecordSourceIcon, useRecordDescription } from '../RecordRow';
import { periodLabel } from '../ReaderDate';
import type { Chapter, Exchange, Scenes } from './chapters';
import { FirstEvening } from './FirstEvening';
import { TentSearch } from './TentSearch';
import { TwoCups } from './TwoCups';

function Reveal({ show, children, className }: { show: boolean; children: ReactNode; className?: string }) {
  // Reserve space before a line arrives so the reader never loses their place.
  return <div aria-hidden={!show} className={cn('motion-safe:transition-[opacity,translate] motion-safe:duration-500',
    !show && 'translate-y-1.5 opacity-0', className)}>{children}</div>;
}

function Conversation({ exchange, replied }: { exchange: Exchange; replied: boolean }) {
  const { t } = useTranslation('demo');
  return <div className="space-y-6">
    <div className={cn(userBubbleClass, 'ml-auto max-w-[91%]')}>
      <p className={userTextClass}>{exchange.user}</p>
    </div>
    <Reveal show={replied} className="flex items-start gap-3">
      <img src={demoAvatar} alt="" className="size-8 shrink-0" />
      <div>
        <p className={cn(assistantNameClass, 'mb-1')}>{t('cast.assistant')}</p>
        <p className={assistantTextClass}>{exchange.reply}</p>
      </div>
    </Reveal>
  </div>;
}

function StoryDate({ at }: { at: string }) {
  const { i18n } = useTranslation('demo');
  const date = parseISO(at.slice(0, 10));
  return <time dateTime={at}>{periodLabel(date, date, i18n.language)}</time>;
}

function DatedPhoto({ photo }: { photo: Scenes['photos']['september'] }) {
  return <figure className="space-y-2">
    <StoryPhoto id={photo.id} className="aspect-4/3 w-full" />
    <figcaption className="text-center text-xs text-muted-foreground">
      <StoryDate at={photo.at} />
    </figcaption>
  </figure>;
}

function Traces({ records, beat, hideSong = false, compact }: {
  records: Scenes['walk'] | Scenes['train'] | Scenes['camp']; beat: number; hideSong?: boolean; compact?: boolean;
}) {
  const { t } = useTranslation('demo');
  const describe = useRecordDescription();
  return <div className="space-y-1">
    {records.map((record, index) => <Reveal key={record.id} show={beat >= (hideSong && index === 3 ? 4 : index)}
      className={cn('flex items-center gap-3 border-b border-border/60 last:border-0', compact ? 'py-1' : 'min-h-14 py-2')}>
      <time className="text-xs tabular-nums text-muted-foreground" dateTime={record.at}>{record.at.slice(11, 16)}</time>
      <RecordSourceIcon source={record.source} className="size-4 shrink-0 text-muted-foreground" />
      <span className="text-sm leading-6">{hideSong && record.source === 'music' ? t('intro.listening')
        : record.source === 'photo' && !record.place ? t('intro.snapshot') : describe(record)}</span>
      {record.source === 'photo' && hideSong && <StoryPhoto id={record.id} className="ml-auto aspect-4/3 w-16" />}
    </Reveal>)}
  </div>;
}

const columns = 'mx-auto grid w-full max-w-[860px] items-center gap-6 md:grid-cols-[0.92fr_1.08fr] md:gap-14';
const single = 'mx-auto w-full max-w-[600px]';
const note = 'text-[13px] leading-6 text-muted-foreground';

function SceneBody({ id, beat, scenes }: { id: Exclude<Chapter['id'], 'start'>; beat: number; scenes: Scenes }) {
  const { t } = useTranslation('demo');
  const { september, october, december } = scenes.photos;
  switch (id) {
    case 'hello': return <div className={single}>
      <Conversation exchange={scenes.hello} replied={beat >= 1} />
      <Reveal show={beat >= 2} className={cn(note, 'ml-11 mt-3 flex items-center gap-1.5')}>
        <Check className="size-3.5" aria-hidden />{t('intro.name')}
      </Reveal>
    </div>;
    case 'walk': return <div className={columns}>
      <StoryPhoto id={september.id} className="mx-auto aspect-4/3 max-h-[36vh] w-auto" />
      <div>
        <p className={cn(note, 'mb-2')}>{t('intro.connections')}</p>
        <Traces records={scenes.walk} beat={beat} compact />
        <Reveal show={beat >= 3} className="mt-5">
          <Conversation exchange={scenes.books} replied={beat >= 4} />
        </Reveal>
      </div>
    </div>;
    case 'sun': return <div className={columns}>
      <StoryPhoto id={october.id} className="mx-auto aspect-4/3 max-h-[36vh] w-auto" />
      <Conversation exchange={scenes.sun} replied={beat >= 1} />
    </div>;
    case 'camp': return <div className="mx-auto w-full max-w-[420px]">
      <Traces records={scenes.camp} beat={beat} />
    </div>;
    case 'train': return <div className={columns}>
      <Traces records={scenes.train} beat={beat} hideSong />
      <Reveal show={beat >= 3} className="space-y-3">
        <p className={cn(note, 'text-right')}>{t('intro.message', { time: scenes.message.at.slice(11, 16) })}</p>
        <div className={userBubbleClass}><p className={userTextClass}>{scenes.message.text}</p></div>
      </Reveal>
    </div>;
    case 'tea': return <div className={cn(single, 'space-y-5')}>
      <p className="text-sm text-muted-foreground">{scenes.tea.before}</p>
      <Reveal show={beat >= 1} className="space-y-1">
        <p className={cn(note, 'text-right')}><StoryDate at={scenes.tea.change.at} /></p>
        <div className={cn(userBubbleClass, 'ml-auto')}><p className={userTextClass}>{scenes.tea.change.text}</p></div>
      </Reveal>
      <Reveal show={beat >= 2}>
        <p className={note}>{t('intro.preference')}</p>
        <p className={assistantTextClass}>{scenes.tea.current}</p>
      </Reveal>
    </div>;
    case 'chair': return <div className="mx-auto max-w-[680px] space-y-5">
      <div className="grid grid-cols-3 gap-3">
        <DatedPhoto photo={september} />
        <DatedPhoto photo={october} />
        <Reveal show={beat >= 1}><DatedPhoto photo={december} /></Reveal>
      </div>
      <Conversation exchange={scenes.chair} replied={beat >= 2} />
    </div>;
  }
}

export function StoryScene({ chapter, beat, scenes }: { chapter: Chapter; beat: number; scenes?: Scenes }) {
  const { t } = useTranslation('demo');
  const first = chapter.id === 'start';
  return <section className="demo-scene-enter mx-auto my-auto w-full max-w-[920px] px-5 py-6 sm:px-8">
    {first && <FirstEvening />}
    {chapter.id === 'camp' && <TentSearch />}
    {chapter.id === 'tea' && <TwoCups />}
    <header className={cn('text-center', first ? 'mt-5' : 'mb-[clamp(1.25rem,4vh,3rem)]',
      (chapter.id === 'tea' || chapter.id === 'camp') && 'mt-3')}>
      <p className="mb-2 text-[13px] text-muted-foreground">
        <StoryDate at={chapter.day} />
        <span aria-hidden className="mx-2">·</span>
        {t(chapter.id === 'train' ? 'intro.kyoto' : 'intro.hangzhou')}
      </p>
      <h1 className="font-editorial text-[clamp(1.6rem,3.2vw,2.25rem)] font-semibold leading-snug">
        {t(`intro.scenes.${chapter.id}`)}
      </h1>
      {first && <p className="mt-4 text-base text-muted-foreground">{t('intro.seven')}</p>}
      {chapter.id === 'chair' && <p className={cn(note, 'mt-1 inline-flex items-center gap-1.5')}>
        <BookOpen className="size-3.5" aria-hidden />{t('intro.album')}
      </p>}
    </header>
    {!first && scenes && <SceneBody id={chapter.id} beat={beat} scenes={scenes} />}
  </section>;
}
