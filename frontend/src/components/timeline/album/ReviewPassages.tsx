import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronDown, Disc3, Layers2 } from 'lucide-react';
import type { ReviewOriginal, ReviewView } from '@/api/modules/timelineReview';
import { cn } from '@/lib/utils';
import { SourceIcon } from '../immersive/SourceIcon';
import { OriginalMenu, type ReadingActions } from './AlbumClips';
import { Reflections } from './Reflections';
import { SealDialog } from './SealedRecords';

export interface PassageActions extends Pick<ReadingActions, 'onMoment' | 'onOriginal'> {
  focus?: string;
  timezone: string;
  onOrganize: (ids: string[]) => void;
  onLess: (id: string) => void;
  disabled: boolean;
}

function Original({item, lead, index, timezone, onMoment, onOriginal, onLess, disabled}: PassageActions & {
  item: ReviewOriginal; lead: boolean; index: number;
}) {
  const {t, i18n} = useTranslation('app');
  const [reflect, setReflect] = useState(false);
  const [seal, setSeal] = useState(false);
  const id = item.event_id;
  const words = item.kind === 'note' || item.kind === 'words';
  const music = item.kind === 'track';
  const date = new Date(item.timestamp * 1000);
  const day = date.toLocaleDateString(i18n.language, {timeZone:timezone,month:'short',day:'numeric',weekday:'short'});
  const label = item.kind === 'operation' ? t('timeline.book.operation.'+item.origin)
    : item.kind === 'title' && item.origin === 'grouped' ? t('timeline.book.kind.grouped')
    : t('timeline.book.kind.'+item.kind);
  return <li className={cn('relative grid min-w-0 gap-x-5 gap-y-2 sm:grid-cols-[7.5rem_minmax(0,1fr)_2rem]', index > 0 && 'mt-5')}>
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 pr-9 text-[13px] sm:block sm:pr-0">
      <button type="button" id={'review-date-'+id} className="py-0.5 font-medium text-foreground/85 hover:underline"
        onClick={() => onMoment(item.timestamp, id)}>{day}</button>
      <span className="flex items-center gap-1.5 text-xs text-muted-foreground sm:mt-1">
        <SourceIcon sourceType={item.source} className="size-3.5"/>{label}
      </span>
    </div>
    <div className="min-w-0">
      <button type="button" id={'review-original-'+id} title={t('timeline.album.original')}
        onClick={() => onOriginal(id)}
        className={cn('group block w-full min-w-0 rounded-md text-left [overflow-wrap:anywhere] hover:text-primary focus-visible:ring-2 focus-visible:ring-ring',
          music && 'flex items-center gap-3', words && 'rounded-l-none border-l-2 border-primary/40 pl-4')}>
        {music && <span className="grid size-10 shrink-0 place-items-center rounded-full bg-primary/10 text-primary">
          <Disc3 className="size-5"/>
        </span>}
        <span className="block min-w-0">
          <span className={cn('block text-[15px] leading-7', words && 'font-editorial text-lg leading-8',
            lead && words && 'text-[21px] leading-9 sm:text-[24px] sm:leading-10',
            lead && !words && 'text-lg font-medium leading-8')}>{item.text}</span>
          {!!(item.detail || item.album) && <span className="mt-0.5 block text-sm leading-6 text-muted-foreground">
            {[item.detail, item.album].filter(Boolean).join(' · ')}
          </span>}
          {music && ['radio','playlist'].includes(item.origin) && <span className="text-xs text-muted-foreground">
            {t('timeline.book.queue')}
          </span>}
        </span>
      </button>
      {reflect && <Reflections anchor={id} onOriginal={onOriginal} onClose={() => setReflect(false)}/>}
    </div>
    <OriginalMenu day={day} disabled={disabled} className="absolute -top-1 right-0 sm:static"
      open={() => onOriginal(id)} reflect={reflect ? undefined : () => setReflect(true)}
      less={() => onLess(id)} seal={() => setSeal(true)}/>
    {seal && <SealDialog eventId={id} source={item.source} onCancel={() => setSeal(false)} onSealed={() => setSeal(false)}/>}
  </li>;
}

function Passage({group, ...actions}: PassageActions & {group:ReviewOriginal[]}) {
  const {t} = useTranslation('app');
  const [expanded, setExpanded] = useState(() => group.some(item => item.event_id === actions.focus));
  const hidden = group.length > 2 && !expanded;
  const lead = group.find(item => item.kind === 'note' || item.kind === 'words') ?? group[0];
  const second = lead === group[group.length - 1] ? group[0] : group[group.length - 1];
  return <li className="py-7">
    <ol className="min-w-0">
      {group.filter(item => !hidden || item === lead || item === second).map((item,index) =>
        <Original key={item.event_id} {...actions} item={item} lead={lead === item} index={index}/>)}
    </ol>
    <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-1 text-xs text-muted-foreground sm:pl-[8.75rem]">
      {group.length > 2 && <button type="button" className="inline-flex items-center gap-1 py-1.5 text-primary hover:underline"
        aria-expanded={expanded} onClick={() => setExpanded(value => !value)}>
        {expanded ? t('timeline.book.collapse') : t('timeline.book.expand',{n:group.length})}
        <ChevronDown className={cn('size-3.5',expanded && 'rotate-180')}/>
      </button>}
      <button type="button" className="inline-flex items-center gap-1 py-1.5 hover:text-foreground hover:underline"
        disabled={actions.disabled} onClick={() => actions.onOrganize(group.map(item => item.event_id))}>
        <Layers2 className="size-3.5"/>{t('timeline.book.draft')}
      </button>
    </div>
  </li>;
}

export function ReviewPassages({passages, ...actions}: PassageActions & {passages: ReviewView['passages']}) {
  return <ol className="divide-y divide-border/60">
    {passages.map(group => <Passage key={group[0].event_id} {...actions} group={group}/>)}
  </ol>;
}
