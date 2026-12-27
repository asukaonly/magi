import { type Ref, Fragment, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronDown } from 'lucide-react';
import type { Evidence, ExperienceDetail } from '@/api/modules/timelineExperiences';
import { OriginalDayLink } from '@/components/timeline/experiences/Common';
import { Button } from '@/components/ui/button';
import { experienceDates } from '@/components/timeline/experiences/dates';
import { useChapterWindow } from './useChapterWindow';
import { useStartDraft } from '@/components/timeline/experiences/useStartDraft';
import { useTimelineState } from '@/components/timeline/experiences/navigation';
import { SourceIcon, observationLabel } from '@/components/timeline/immersive/SourceIcon';
import { NearbyMoments } from '@/components/timeline/immersive/NearbyMoments';
import { HistoryReader } from '@/components/timeline/HistoryReader';
import { RecordCaption } from '@/components/timeline/RecordCaption';
import { MemoryEvidenceButton } from '@/components/memory/evidence/MemoryEvidenceButton';
import { ExperienceChapter } from '@/components/timeline/experiences/reading';
import { ChapterPhotos } from '@/components/timeline/experiences/photos/ReaderPhoto';
import { slotFor, type ExperiencePhotos } from '@/components/timeline/experiences/photos/useExperiencePhotos';
import { cn } from '@/lib/utils';

type Section = ExperienceDetail['reading_sections'][number];

// scrollIntoView can also move the desktop grid and hide the sticky return link.
function positionInReader(target: HTMLElement, kind: 'chapter' | 'record') {
  const panel = target.closest('main');
  if (!panel) return;
  const inset = kind === 'chapter' ? 64 : Math.min(192, panel.clientHeight * 0.26);
  panel.scrollTop += target.getBoundingClientRect().top - panel.getBoundingClientRect().top - inset;
}

interface Reader {
  item: ExperienceDetail;
  photos: ExperiencePhotos;
  active?: string;
  linked?: string;
  toggle: (id: string) => void;
  open: (id: string) => void;
}

export function ExperienceReading({item, photos}: {item: ExperienceDetail; photos: ExperiencePhotos}) {
  const {t} = useTranslation('app');
  const {eventId, calendar} = useTimelineState();
  const [active, setActive] = useState(eventId);
  const [around, setAround] = useState<string>();
  const draft = useStartDraft(item.version);
  const chapters = new Map(item.chapters.map(chapter => [chapter.chapter_id, chapter]));
  const reader: Reader = {
    item, photos, active, linked:eventId, open: setAround,
    toggle: id => setActive(current => id === current ? undefined : id),
  };
  const positions = useRef<(HTMLElement | null)[]>([]);
  const missing = eventId && !item.source_event_ids.includes(eventId);
  const sections = item.reading_sections.map(group => {
    const chapter = group.chapter_id ? chapters.get(group.chapter_id) : undefined;
    const title = chapter?.title ?? (chapters.size ? t('timeline.readExperience.other') : t('timeline.curate.records', {count:group.count}));
    return {group, chapter, title};
  });
  return <div className="divide-y divide-border/60 border-t border-border/60">
    {missing && <p role="status" className="py-3 text-sm text-muted-foreground">{t('timeline.readExperience.missing')}</p>}
    {sections.length >= 3 && <nav aria-label={t('timeline.readExperience.contents')} className="flex flex-wrap gap-x-5 gap-y-1 py-3">
      {sections.map(({group, title}, index) => <button key={JSON.stringify(group.chapter_id)} className="py-1 text-sm text-primary hover:underline wrap-anywhere"
        onClick={() => {
          const section = positions.current[index];
          if (!section) return;
          section.focus({preventScroll:true});
          positionInReader(section, 'chapter');
        }}>{title}<span className="ml-1.5 text-xs tabular-nums text-muted-foreground">{group.count}</span></button>)}
    </nav>}
    {sections.map(({group, chapter, title}, index) =>
      <ChapterSection key={JSON.stringify(group.chapter_id)} anchor={element => {positions.current[index] = element;}}
        group={group} title={title} index={chapter ? index + 1 : undefined} summary={chapter?.summary} reader={reader}/>)}
    {around && <HistoryReader initialAnchor={around} onClose={() => setAround(undefined)} busy={draft.busy}
      disabledEventIds={item.source_event_ids} excludedEventIds={item.excluded_event_ids}
      onChoose={item.progress === 'ongoing' && item.status === 'active' ? ids =>
        void draft.start({event_ids: ids, target_experience_id:item.experience_id}, calendar, item.experience_id) : undefined}/>}
  </div>;
}

function ChapterSection({anchor, group, title, index, summary, reader}: {
  anchor: Ref<HTMLElement>; group: Section; title: string; index?: number; summary?: string; reader: Reader;
}) {
  const {t, i18n} = useTranslation('app');
  const {page, loading, failed, close, load} = useChapterWindow(reader.item, group, reader.active);
  const {count} = group;
  const selection = reader.photos.selection(reader.item, slotFor(group.chapter_id), group.images);
  const illustrated = selection.inline.length > 0;
  const canFold = !!summary || illustrated;
  const [disclosed, setDisclosed] = useState(() => group.records.some(r => r.event_id === reader.linked));
  const showRecords = !canFold || disclosed;
  const expanded = !!(page || loading || failed);
  const records = page?.items ?? group.records;
  const dates = records.map(record => experienceDates(record.timestamp, record.timestamp, i18n.language));
  const byDay = dates[0] !== dates[dates.length - 1];
  const retry = failed && <div role="alert" className="py-2 text-sm text-muted-foreground">
    {t('timeline.find.failed')}
    <Button size="sm" variant="ghost" onClick={() => void load(failed)}>{t('timeline.review.retry')}</Button>
  </div>;
  return <ExperienceChapter ref={anchor} tabIndex={-1} aria-label={title} className="outline-hidden"
    title={title} number={index} summary={summary}
    meta={index && <time>{experienceDates(group.records[0].timestamp, group.records[group.records.length-1].timestamp, i18n.language)}</time>}
    photos={selection.gallery.length > 0 && <ChapterPhotos item={reader.item} selection={selection} fail={reader.photos.fail}/>}>
    {canFold && <button type="button" aria-expanded={disclosed}
      className="inline-flex items-center gap-1 py-1 text-xs text-muted-foreground hover:text-foreground"
      onClick={() => setDisclosed(!disclosed)}>
      {t(disclosed ? 'timeline.readExperience.photos.closeRecords' : 'timeline.readExperience.photos.originals', {count})}
      <ChevronDown aria-hidden className={cn('size-3', disclosed && 'rotate-180')}/>
    </button>}
    {showRecords && <div>
      {count > group.records.length && <button type="button" aria-expanded={expanded}
        className="inline-flex items-center gap-1 py-1 text-sm text-primary hover:underline"
        onClick={() => {if (expanded) close(); else void load('start');}}>
        {t(expanded ? 'timeline.readExperience.collapse' : 'timeline.readExperience.show', {count})}
        <ChevronDown aria-hidden className={cn('size-4', expanded && 'rotate-180')}/>
      </button>}
      {failed !== 'later' && retry}
      {loading && <p role="status" className="py-2 text-sm text-muted-foreground">{t('common.loading')}</p>}
      {page?.previous_cursor && failed !== 'earlier' && <Button variant="outline" size="sm" disabled={loading}
        onClick={() => void load('earlier')}>{t('timeline.find.before')}</Button>}
      {records.map((record, position) => <Fragment key={record.event_id}>
        {byDay && dates[position] !== dates[position - 1] &&
          <h3 className="mt-4 border-b border-border/50 pb-1 text-sm font-medium text-muted-foreground">{dates[position]}</h3>}
        <ReadingRow record={record} reader={reader} byDay={byDay} expanded={!!page} boundary={page?.boundary === record.event_id}/>
      </Fragment>)}
      {failed === 'later' && retry}
      {page?.next_cursor && failed !== 'later' && <Button variant="outline" size="sm" disabled={loading}
        onClick={() => void load('later')}>{t('timeline.find.after')}</Button>}
    </div>}
  </ExperienceChapter>;
}

function ReadingRow({reader, record, byDay, expanded, boundary}: {
  reader: Reader; record: Evidence; byDay: boolean; expanded: boolean; boundary: boolean;
}) {
  const {t, i18n} = useTranslation('app');
  const focus = useRef<HTMLElement>(null);
  const active = reader.active === record.event_id;
  // Continue at the adjacent new record without changing the selected original.
  useLayoutEffect(() => {
    const row = focus.current;
    if (!boundary || !row) return;
    row.focus({preventScroll:true});
    positionInReader(row, 'record');
  }, [boundary]);
  const date = new Date(record.timestamp * 1000);
  const source = observationLabel(record.source, record.timestamp, t);
  useEffect(() => {
    const row = focus.current;
    if (!row || reader.linked !== record.event_id || !active) return;
    row.focus({preventScroll:true});
    positionInReader(row, 'record');
    // The last linked row can only scroll far enough once its nearby records arrive.
    if (typeof ResizeObserver === 'undefined') return;
    const height = row.offsetHeight;
    const observer = new ResizeObserver(() => {
      if (row.offsetHeight <= height) return;
      observer.disconnect();
      if (document.activeElement === row) positionInReader(row, 'record');
    });
    observer.observe(row);
    return () => observer.disconnect();
  }, [active, reader.linked, record.event_id, expanded]);

  return <article ref={focus} tabIndex={-1} aria-current={active || undefined}
    className={cn('group rounded-md px-2 py-3 outline-hidden focus-visible:ring-1 focus-visible:ring-ring', active && 'bg-accent/50')}>
    <div className="flex flex-wrap items-start gap-x-3 gap-y-1">
      <div className="min-w-0 flex-1 basis-56">
        <button type="button" className="flex max-w-full items-start gap-2.5 rounded-sm text-left hover:text-primary"
          aria-expanded={active} onClick={() => reader.toggle(record.event_id)}>
          <SourceIcon sourceType={record.source} className="mt-1 size-4 shrink-0"/>
          <span className="whitespace-pre-wrap leading-6 wrap-anywhere">
            <RecordCaption title={record.content_preview || source} compact={record.compact_title}/>
          </span>
        </button>
        <div className="mt-1 ml-[26px] flex flex-wrap items-center gap-x-3 gap-y-1 text-xs leading-5 text-muted-foreground">
          <time dateTime={date.toISOString()}>{date.toLocaleString(i18n.language, {dateStyle:byDay ? undefined : 'medium', timeStyle:'short'})}</time>
          <span>{source}</span>
          {record.correction_status && record.correction_status !== 'uncorrected' && <span>{t(`timeline.find.${record.correction_status}`)}</span>}
        </div>
      </div>
      <div className="ml-[26px] flex items-center gap-3">
        <button type="button" aria-expanded={active} onClick={() => reader.toggle(record.event_id)}
          className="inline-flex items-center gap-0.5 text-xs text-primary hover:underline">
          {t('timeline.find.around')}<ChevronDown aria-hidden className={cn('size-3', active && 'rotate-180')}/>
        </button>
        <OriginalDayLink item={reader.item} record={record}/>
        <MemoryEvidenceButton compact target={{title:record.content_preview, eventIds:[record.event_id]}}/>
      </div>
    </div>
    {active && <NearbyMoments key={record.event_id} original={record.event_id} onAround={reader.open}/>}
  </article>;
}
