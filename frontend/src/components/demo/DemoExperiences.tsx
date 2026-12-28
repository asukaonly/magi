import { useRef } from 'react';
import { parseISO } from 'date-fns';
import { useQuery } from '@tanstack/react-query';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { PanelStatus } from '@/components/ui/panel-status';
import { formatExperienceDates } from '@/components/timeline/experiences/dates';
import {
  ExperienceChapter, ExperienceContents, ExperienceHeader, ExperienceListItem, ExperienceReader,
} from '@/components/timeline/experiences/reading';
import type { DemoExperience, DemoExperiences as Collection, DemoSuggestion } from '@/runtime/demo/contracts';
import { RecordRow } from './RecordRow';
import { ChapterPhotos, ExperienceCover, useReadingCover } from './DemoPhoto';
import { evidenceKey, originalIds } from './readerQueries';
import { Originals, ReaderLink, ReaderStatus, TRAIN_DAY, TRAIN_TRACK, useDemoExperiences } from './ReaderControls';
import { useReadingPosition } from './useReadingPosition';
import { GuideNote } from './GuideNote';
import { useGuideDestination } from './useGuideProgress';
import type { ReaderProps } from './visit';

interface ExperiencesProps extends ReaderProps {
  experienceId?: string;
}

function ChapterRecords({ visit, ids }: { visit: ReaderProps; ids: string[] }) {
  const { client, openEvidence } = visit;
  const query = useQuery({
    queryKey: evidenceKey(ids),
    queryFn: ({ signal }) => client.evidence(ids, signal),
    retry: false,
  });
  if (!query.data) return <ReaderStatus query={query} />;
  return (
    <ul>
      {query.data.records.map(record => (
        <li key={record.id}>
          <RecordRow record={record} showDay onClick={() => openEvidence([record.id])} />
        </li>
      ))}
    </ul>
  );
}

function Suggestion({ visit, offer, target }: { visit: ReaderProps; offer: DemoSuggestion; target?: DemoExperience }) {
  const { t } = useTranslation('demoReader');
  const { state, decide, busy, goExperience } = visit;
  return (
    <section className="space-y-3 rounded-xl bg-muted/45 px-4 py-5 sm:px-6">
      <div className="flex flex-wrap items-center gap-x-4 text-xs text-muted-foreground">
        {t(offer.kind)}
        {target && <ReaderLink label={target.title} onClick={() => goExperience(target.id)} />}
      </div>
      <h2 className="font-editorial text-xl font-semibold">{offer.title}</h2>
      <p className="text-sm leading-6">{offer.text}</p>
      <ChapterRecords visit={visit} ids={offer.refs} />
      <div className="flex flex-wrap items-center gap-2">
        {state.actions[offer.id]?.map(action => {
          const accept = action.to === 'accepted';
          return (
            <Button key={action.to} disabled={busy} size="sm" variant={accept ? 'secondary' : 'ghost'}
              onClick={() => decide(offer.id, action.to)}>
              {t(accept ? (offer.kind === 'new' ? 'acceptNew' : 'acceptAppend') : 'skip')}
            </Button>
          );
        })}
      </div>
    </section>
  );
}

function Shelf({ collection, visit }: { collection: Collection; visit: ReaderProps }) {
  const { t } = useTranslation('demoReader');
  return (
    <>
      <h1 className="font-editorial text-2xl font-semibold">{t('shelf')}</h1>
      {visit.guide && <GuideNote guide={visit.guide} text={t('demo:guide.album')} className="mt-3" />}
      <ul className="mt-4 divide-y divide-border/60">
        {collection.saved.map(item => (
          <li key={item.id}>
            <Button data-reader-anchor={item.id} variant="ghost" className="h-auto w-full px-2 py-4"
              onClick={() => visit.goExperience(item.id)}>
              <ExperienceListItem title={item.title} summary={item.chapters[0]?.text} cover={<ExperienceCover item={item} />}
                meta={<>
                  {item.status === 'ongoing' && <span>{t('ongoing')}</span>}
                  <span>{t('chapters', { count: item.chapters.length })}</span>
                </>} />
            </Button>
          </li>
        ))}
      </ul>
      {collection.suggestions.length > 0 && (
        <section className="mt-7 space-y-2">
          <h2 className="text-sm font-medium text-muted-foreground">{t('suggestions')}</h2>
          {collection.suggestions.map(offer => (
            <Button data-reader-anchor={offer.id} key={offer.id} variant="ghost" className="h-auto w-full justify-start gap-3 whitespace-normal bg-muted/40 px-4 py-3 text-left"
              onClick={() => visit.goExperience(offer.id)}>
              <span className="shrink-0 text-xs text-muted-foreground">{t(offer.kind)}</span>
              <span className="flex-1">{offer.title}</span>
              <ChevronRight className="h-4 w-4 shrink-0" aria-hidden />
            </Button>
          ))}
        </section>
      )}
    </>
  );
}

function Experience({ item, offer, visit }: { item: DemoExperience; offer?: DemoSuggestion; visit: ReaderProps }) {
  const { t, i18n } = useTranslation('demoReader');
  const { state, openEvidence, goFriday, goDay, goStory } = visit;
  const positions = useRef<(HTMLElement | null)[]>([]);
  const cover = useReadingCover(item, visit);
  useGuideDestination(visit.markRead, item.id === 'seat' && 'bookshop');
  const days = item.chapters.flatMap(chapter => [chapter.start, chapter.end]).sort();
  const dates = (start: string, end: string) => formatExperienceDates(parseISO(start), parseISO(end), i18n.language);
  const stories = state.stories.filter(story => story.experiences.includes(item.id) && story.id !== 'rest');
  return (
    <>
      <ExperienceHeader title={item.title} {...cover} meta={<>
        <time>{dates(days[0], days[days.length - 1])}</time>
        <span className="text-primary">{t(`app:timeline.curate.filters.${item.status}`)}</span>
      </>} />
      <div className="mt-5 divide-y divide-border/60 border-t border-border/60">
        <ExperienceContents sections={item.chapters.map(chapter => ({ title: chapter.title, count: chapter.refs.length }))}
          onJump={index => {
            const section = positions.current[index];
            section?.focus({ preventScroll: true });
            section?.scrollIntoView?.({ block: 'start' });
          }}/>
        {item.chapters.map((chapter, index) => (
          <ExperienceChapter key={chapter.refs.join('/')} title={chapter.title !== item.title && chapter.title}
            ref={element => { positions.current[index] = element; }} tabIndex={-1} aria-label={chapter.title}
            className="outline-hidden" meta={<time>{dates(chapter.start, chapter.end)}</time>}
            number={index + 1} summary={chapter.text}
            photos={chapter.text && <ChapterPhotos ids={chapter.refs} visit={visit} />}>
            {!chapter.text && <ChapterRecords visit={visit} ids={chapter.refs} />}
            <Originals ids={chapter.refs} open={openEvidence} />
          </ExperienceChapter>
        ))}
      </div>
      {offer && <Suggestion visit={visit} offer={offer} />}
      {visit.guide && item.id === 'seat' && <GuideNote guide={visit.guide} className="mt-4" text={t('demo:guide.album')}>
        <ReaderLink label={t('demo:guide.tea')} onClick={visit.guide.showPreference} />
      </GuideNote>}
      <div className="mt-4 flex flex-wrap items-center gap-x-6 gap-y-2 border-t border-border/60 pt-5">
        {item.id === 'journey' && <ReaderLink label={t('train')} onClick={() => goDay(TRAIN_DAY, TRAIN_TRACK)} />}
        {stories.map(story => <ReaderLink key={story.id} label={story.title} onClick={() => goStory(story.id)} />)}
        {item.id === 'journey' && <ReaderLink label={t('friday')} onClick={goFriday} />}
      </div>
    </>
  );
}

function Detail({ collection, visit, id }: { collection: Collection; visit: ReaderProps; id: string }) {
  const { t } = useTranslation('demoReader');
  const proposal = collection.suggestions.find(item => item.id === id);
  if (proposal) {
    return <Suggestion visit={visit} offer={proposal} target={collection.saved.find(item => item.id === proposal.target)} />;
  }
  const albumId = id === 'pin' && visit.state.decisions.pin === 'accepted' ? 'atlas' : id;
  const album = collection.saved.find(item => item.id === albumId);
  if (!album) {
    const count = id === 'tower' && visit.state.transcript.find(turn => turn.id === 'count');
    return <>
      <PanelStatus message={t('skipped')} />
      {count && <ChapterRecords visit={visit} ids={originalIds(count)} />}
    </>;
  }
  // Open the newly added chapter directly when the reader came from its suggestion.
  if (id !== album.id && album.chapters.length) {
    const latest = album.chapters[album.chapters.length - 1];
    return (
      <section className="space-y-4">
        <ReaderLink label={album.title} onClick={() => visit.goExperience(album.id)} />
        <h1 className="font-editorial text-xl font-semibold">{latest.title}</h1>
        <ChapterRecords visit={visit} ids={latest.refs} />
        <ReaderLink label={t('backToMap')} onClick={() => visit.goStory('return')} />
      </section>
    );
  }
  const continuation = collection.suggestions.find(item => item.target === album.id);
  return <Experience item={album} offer={continuation} visit={visit} />;
}

export function DemoExperiences(visit: ExperiencesProps) {
  const { t } = useTranslation('demoReader');
  const { experienceId, goExperience } = visit;
  const query = useDemoExperiences(visit);
  const viewport = useReadingPosition(visit.position, !!query.data);
  return (
    <div ref={viewport} key={experienceId} className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
      <ExperienceReader className="px-4 pb-10 pt-6 sm:px-7">
        {experienceId && (
          <Button variant="ghost" size="sm" className="-ml-2 mb-2 gap-1 px-2" onClick={() => goExperience()}>
            <ChevronLeft className="h-4 w-4" aria-hidden /> {t('all')}
          </Button>
        )}
        {experienceId === 'tower' && visit.continueFriday &&
          <ReaderLink label={t('friday')} onClick={visit.goFriday} />}
        {!query.data ? <ReaderStatus query={query} />
          : experienceId ? <Detail collection={query.data} visit={visit} id={experienceId} />
            : <Shelf collection={query.data} visit={visit} />}
      </ExperienceReader>
    </div>
  );
}
