import { useLayoutEffect } from 'react';
import { useQuery } from '@tanstack/react-query';
import { parseISO } from 'date-fns';
import { ChevronRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { PanelStatus } from '@/components/ui/panel-status';
import type { DemoRecord, DemoTimeline as Timeline } from '@/runtime/demo/contracts';
import { RecordRow } from './RecordRow';
import { originalIds } from './readerQueries';
import { Originals, ReaderLink, ReaderStatus, TRAIN_DAY, TRAIN_TRACK, useDemoExperiences } from './ReaderControls';
import { periodLabel, ReaderDate, type ReadingPeriod } from './ReaderDate';
import { useReadingPosition } from './useReadingPosition';
import { GuideNote } from './GuideNote';
import { useGuideDestination } from './useGuideProgress';
import type { ReaderProps } from './visit';

interface TimelineProps extends ReaderProps {
  day: string;
  recordId?: string;
  scale?: ReadingPeriod['scale'];
  readChapters?: boolean;
  onPeriodChange: (period: ReadingPeriod & { readChapters: boolean }) => void;
}

type RecordsProps = Pick<TimelineProps, 'openThread' | 'openEvidence' | 'recordId'> & {
  records: DemoRecord[];
  compact?: boolean;
};

function Records({ records, openThread, openEvidence, recordId, compact }: RecordsProps) {
  if (!records.length) return null;
  return (
    <ul>
      {records.map(record => (
        <li key={record.id} aria-current={record.id === recordId ? 'true' : undefined}
          className={cn('rounded-lg aria-[current=true]:bg-accent/50', record.source === 'chat' && record.role === 'assistant' &&
            'relative text-muted-foreground before:absolute before:inset-y-2 before:left-0 before:w-0.5 before:rounded-full before:bg-border')}>
          <RecordRow compact={compact} record={record} onClick={() => {
            if (record.source === 'chat') openThread(record.thread, record.id);
            else openEvidence([record.id]);
          }} />
        </li>
      ))}
    </ul>
  );
}

function JourneyDay({ visit, records }: { visit: TimelineProps; records: DemoRecord[] }) {
  const { t } = useTranslation('demoReader');
  const experiences = useDemoExperiences(visit);
  if (!experiences.data) return <ReaderStatus query={experiences} />;

  const journey = experiences.data.saved.find(item => item.id === 'journey');
  const chapters = journey?.chapters.filter(chapter => records.some(row => chapter.refs.includes(row.id)));
  if (!journey || !chapters?.length) return <Records {...visit} records={records} />;
  const song = visit.state.transcript.find(turn => turn.id === 'train');
  const songIds = song ? originalIds(song) : [];
  const songTitle = t('songEvidence', { count: songIds.length });

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
        <h1 className="text-sm font-medium">{t('highlights', { count: chapters.length })}</h1>
        <Button variant="outline" size="xs" onClick={() => visit.onPeriodChange({ day: visit.day, scale: 'day', readChapters: false })}>
          {t('seeDay')}
        </Button>
      </div>
      <div className="flex flex-wrap items-center gap-x-5">
        <ReaderLink label={journey.title} onClick={() => visit.goExperience(journey.id)} />
        {songIds.length > 0 && (
          <ReaderLink label={songTitle} onClick={() => visit.openEvidence(songIds, songTitle)} />
        )}
      </div>
      <div className="divide-y divide-border/60">
        {chapters.map(chapter => {
          // Replies belong beside the original message, never in its evidence count.
          const rows = records.filter(row => chapter.refs.includes(
            row.source === 'chat' && row.role === 'assistant' ? row.reply_to : row.id,
          ));
          return (
            <section key={chapter.title} className="space-y-1 py-2 last:pb-0">
              <div className="flex flex-wrap items-baseline justify-between gap-x-4">
                <h2 className="font-editorial text-xl font-semibold">{chapter.title}</h2>
                <Originals chapter={chapter.title} ids={chapter.refs} open={visit.openEvidence} />
              </div>
              <Records {...visit} compact records={rows} />
            </section>
          );
        })}
      </div>
    </>
  );
}

interface ReviewProps {
  data: Timeline;
  visit: TimelineProps;
  onChange: (period: ReadingPeriod) => void;
}

function Periods({ data, visit, onChange }: ReviewProps) {
  const { t, i18n } = useTranslation('demoReader');
  const { viewport, period_review: review } = data.viewport;
  // The memory reader caches the edition's complete set of authored recaps.
  const { data: recaps } = useQuery({
    queryKey: ['demo', visit.state.revision, 'memories'],
    queryFn: ({ signal }) => visit.client.memories(signal),
    select: result => result.recaps,
    retry: false,
  });
  // The viewport owns the calendar. The viewer's computer may be in another timezone.
  const formatter = new Intl.DateTimeFormat('en', {
    timeZone: viewport.timezone, year: 'numeric', month: '2-digit', day: '2-digit',
  });
  function isoDay(timestamp: number) {
    const parts = formatter.formatToParts(timestamp);
    return ['year', 'month', 'day'].map(type => parts.find(part => part.type === type)?.value).join('-');
  }
  return (
    <ul className="divide-y divide-border/60">
      {review?.periods.map(row => {
        const day = isoDay(row.start * 1000);
        const end = isoDay(row.end * 1000 - 1);
        // Weeks at month boundaries can be shorter than the authored recap.
        const recap = recaps?.find(item => item.start === day && item.end === end);
        const sources = row.source_types.slice(0, 3).map(source => t(`demo:sources.${source}`));
        return (
          <li key={row.start}>
            <Button variant="ghost" className="h-auto w-full flex-wrap justify-start gap-x-4 gap-y-1 whitespace-normal px-2 py-4 text-left"
              onClick={() => onChange({ day, scale: row.scale })}>
              <span className="basis-28 whitespace-nowrap text-foreground">{periodLabel(parseISO(day), parseISO(end), i18n.language)}</span>
              <span className={cn('min-w-24 flex-1 break-words font-normal leading-6', !recap && 'text-muted-foreground')}>
                {row.event_count ? recap?.title ?? sources.join(' · ') : t('periodEmpty')}
              </span>
              {row.event_count > 0 && (
                <span className="text-xs font-normal tabular-nums text-muted-foreground">{t('periodCount', { count: row.event_count })}</span>
              )}
              <ChevronRight aria-hidden className="h-4 w-4 text-muted-foreground" />
            </Button>
          </li>
        );
      })}
    </ul>
  );
}

function Review({ data, visit, onChange }: ReviewProps) {
  const { t } = useTranslation('demoReader');
  const links = data.scale === 'day'
    ? data.viewport.clusters.flatMap(cluster => cluster.experiences ?? [])
    : data.viewport.period_review?.reading.stories ?? [];
  const experiences = new Map(links.map(link => [link.experience_id, link.title]));
  return (
    <>
      {data.recaps.map(recap => (
        <article key={recap.id} className="mb-3 space-y-1.5 border-l-2 border-accent pl-4">
          <p className="text-xs text-muted-foreground">{t('review')}</p>
          <h2 className="font-editorial text-xl font-semibold">{recap.title}</h2>
          <p className="text-sm leading-7">{recap.text}</p>
          <Originals ids={recap.refs} open={visit.openEvidence} />
        </article>
      ))}
      {experiences.size > 0 && (
        <div className="mb-2 flex flex-wrap gap-x-6">
          {Array.from(experiences, ([id, title]) => (
            <ReaderLink key={id} label={title} onClick={() => visit.goExperience(id)} />
          ))}
        </div>
      )}
      {data.scale !== 'day' ? <Periods data={data} visit={visit} onChange={onChange} />
        : data.records.length ? <Records {...visit} records={data.records} />
          : <PanelStatus message={t('empty')} />}
    </>
  );
}

export function DemoTimeline(visit: TimelineProps) {
  const { t } = useTranslation('demoReader');
  const { client, state, day, scale = 'day', recordId, onPeriodChange } = visit;
  const train = day === TRAIN_DAY && scale === 'day';
  const directToChapters = recordId === TRAIN_TRACK || recordId === '1124-1038';
  const guided = train && (visit.readChapters ?? directToChapters);
  const changePeriod = (period: ReadingPeriod) => onPeriodChange({ ...period, readChapters: false });
  const query = useQuery({
    queryKey: ['demo', state.revision, 'timeline', day, scale],
    queryFn: ({ signal }) => client.timeline(day, scale, signal),
    retry: false,
  });
  const note = train && query.data?.records.find(row => row.id === '1124-2116' && row.source === 'note');
  const noteTitle = note && t('eveningNote', { time: note.at.slice(11, 16) });
  useGuideDestination(visit.markRead, train && !!query.data && 'trainDay');
  const body = useReadingPosition(visit.position, !!query.data);
  useLayoutEffect(() => {
    const panel = body.current;
    if (!panel || visit.position?.top !== undefined) return;
    const target = !guided && !directToChapters && recordId && panel.querySelector('li[aria-current="true"]');
    panel.scrollTop = target
      ? panel.scrollTop + target.getBoundingClientRect().top - panel.getBoundingClientRect().top - 40
      : 0;
  }, [body, day, scale, guided, directToChapters, query.data, recordId, visit.position]);

  return (
    <div className="mx-auto flex min-h-0 w-full max-w-3xl flex-1 flex-col px-4 sm:px-7">
      <ReaderDate day={day} scale={scale} edition={state.edition} onChange={changePeriod} />
      {visit.guide && !train && scale === 'day' && <GuideNote guide={visit.guide}
        text={t('demo:guide.calendar')} className="mt-2">
        <ReaderLink label={t('demo:guide.chair')} onClick={() => visit.goExperience('seat')} />
      </GuideNote>}
      <div ref={body} className={cn('-mx-2 min-h-0 overflow-y-auto overscroll-contain px-2',
        guided ? 'pt-2' : 'flex-1 pb-10 pt-4')}>
        {train && !guided && (
          <div className="mb-1 flex justify-end">
            <Button variant="outline" size="xs" onClick={() => onPeriodChange({ day, scale, readChapters: true })}>
              {t('seeChapters')}
            </Button>
          </div>
        )}
        {!query.data ? <ReaderStatus query={query} />
          : guided ? <JourneyDay visit={visit} records={query.data.records} />
            : <Review data={query.data} visit={visit} onChange={changePeriod} />}
      </div>
      {train && query.data && (
        <footer className="shrink-0 border-t border-border/60 py-3">
          {visit.guide && note && <GuideNote guide={visit.guide} className="mb-1" text={t('demo:guide.day')} />}
          <div className="flex flex-wrap items-center justify-between gap-2">
            {note && noteTitle && <ReaderLink label={noteTitle} onClick={() => visit.openEvidence([note.id], noteTitle)} />}
            <Button size="sm" variant="secondary" onClick={visit.goFriday}>
              {t('fridayLater')} <ChevronRight className="h-4 w-4" aria-hidden />
            </Button>
          </div>
        </footer>
      )}
    </div>
  );
}
