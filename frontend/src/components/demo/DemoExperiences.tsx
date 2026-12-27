import { evidenceKey, originalIds } from './readerQueries';
import { useQuery } from '@tanstack/react-query';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { PanelStatus } from '@/components/ui/panel-status';
import type { DemoExperience, DemoExperiences as Collection, DemoSuggestion } from '@/runtime/demo/contracts';
import { RecordRow } from './RecordRow';
import { ChapterPhotos, ExperienceCover } from './DemoPhoto';
import { Originals, ReaderLink, ReaderStatus, TRAIN_DAY, TRAIN_TRACK, useDemoExperiences } from './ReaderControls';
import { useReadingPosition } from './useReadingPosition';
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
      <ul className="mt-4 divide-y divide-border/60">
        {collection.saved.map(item => (
          <li key={item.id}>
            <Button data-reader-anchor={item.id} variant="ghost" className="h-auto w-full justify-between gap-3 whitespace-normal px-2 py-4 text-left"
              onClick={() => visit.goExperience(item.id)}>
              <ExperienceCover item={item} />
              <span className="min-w-0 flex-1 space-y-1.5 font-normal">
                <span className="block font-editorial text-lg font-semibold text-foreground">{item.title}</span>
                <span className="line-clamp-1 text-sm text-muted-foreground">{item.chapters[0]?.text}</span>
              </span>
              <span className="flex shrink-0 flex-col items-end gap-1 text-xs text-muted-foreground sm:flex-row sm:items-center sm:gap-2">
                {item.status === 'ongoing' && <span>{t('ongoing')}</span>}
                {t('chapters', { count: item.chapters.length })}
                <ChevronRight className="h-4 w-4" aria-hidden />
              </span>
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
  const { t } = useTranslation('demoReader');
  const { state, openEvidence, goFriday, goDay, goStory } = visit;
  const stories = state.stories.filter(story => story.experiences.includes(item.id) && story.id !== 'rest');
  return (
    <>
      <div className="mb-2 mt-3 flex flex-wrap items-baseline gap-x-4">
        <h1 className="font-editorial text-2xl font-semibold">{item.title}</h1>
        <span className="text-xs text-muted-foreground">{t(item.status)}</span>
      </div>
      <div className="divide-y divide-border/60">
        {item.chapters.map(chapter => (
          <section key={chapter.refs.join('/')} className="space-y-2 py-5">
            {chapter.title !== item.title && <h2 className="font-editorial text-lg font-semibold">{chapter.title}</h2>}
            {chapter.text
              ? <>
                  <p className="text-sm leading-7">{chapter.text}</p>
                  <ChapterPhotos ids={chapter.refs} />
                </>
              : <ChapterRecords visit={visit} ids={chapter.refs} />}
            <Originals ids={chapter.refs} open={openEvidence} />
          </section>
        ))}
      </div>
      {offer && <Suggestion visit={visit} offer={offer} />}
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
      <div className="mx-auto w-full max-w-3xl px-4 pb-10 pt-6 sm:px-7">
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
      </div>
    </div>
  );
}
