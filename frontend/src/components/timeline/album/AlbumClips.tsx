import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Bookmark, ChevronDown, Ellipsis } from 'lucide-react';
import type { AlbumItem } from '@/api/modules/timelineAlbum';
import { experienceApi } from '@/api/modules/timelineExperiences';
import { TimelineImage } from '@/components/media/TimelineImage';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { cn } from '@/lib/utils';
import { asEventHandler } from '@/utils/as-event-handler';
import { sourceKey } from '../experiences/photos/usePhotoAccounts';
import type { ExperiencePhotos } from '../experiences/photos/useExperiencePhotos';
import { observationLabel, SourceIcon } from '../immersive/SourceIcon';
import { AlbumCue } from './AlbumCue';
import { Reflections } from './Reflections';
import { SealDialog } from './SealedRecords';

export interface ReadingActions {
  onOriginal: (id:string) => void;
  onMoment: (timestamp:number, id:string) => void;
  onExperience: (key:string, id:string) => void;
}

export function OriginalMenu({day, disabled, open, reflect, less, seal, className}: {
  day: string;
  disabled: boolean;
  open: () => void;
  reflect?: () => void;
  less: () => void;
  seal: () => void;
  className?: string;
}) {
  const {t} = useTranslation('app');
  return <DropdownMenu>
    <DropdownMenuTrigger aria-label={t('timeline.album.more',{day})} disabled={disabled}
      className={cn('grid size-8 place-items-center rounded-md text-muted-foreground hover:bg-muted', className)}>
      <Ellipsis className="size-4"/>
    </DropdownMenuTrigger>
    <DropdownMenuContent align="end">
      <DropdownMenuItem onSelect={open}>{t('timeline.album.original')}</DropdownMenuItem>
      {reflect && <DropdownMenuItem onSelect={reflect}>{t('timeline.linkedNotes.open')}</DropdownMenuItem>}
      <DropdownMenuItem onSelect={less}>{t('timeline.curate.less')}</DropdownMenuItem>
      <DropdownMenuItem onSelect={seal}>{t('timeline.seal.action')}</DropdownMenuItem>
    </DropdownMenuContent>
  </DropdownMenu>;
}

type Props = ReadingActions & {
  items: AlbumItem[];
  timezone: string;
  photos: ExperiencePhotos;
  less: (id:string) => void;
  disabled: boolean;
  allowBridge: boolean;
};

function Bridge({item, onExperience}: Pick<Props,'onExperience'> & {item:AlbumItem}) {
  const {t,i18n} = useTranslation('app');
  const [line, setLine] = useState<string>();
  const [pending, setPending] = useState(false);
  const [rating, setRating] = useState('');
  const begin = useRequestOwner(item.event_id);
  const key = item.experience_id;
  if (!key) return null;
  const expand = asEventHandler(async () => {
    if (pending) return;
    if (line) {setLine(undefined);return;}
    const current = begin('bridge');
    setPending(true);
    try {
      const record = await experienceApi.get(key, false, item.event_id);
      if (!current()) return;
      const {time_start:start, time_end:end} = record;
      const asDate = (timestamp:number) => new Date(timestamp * 1000).toLocaleDateString(i18n.language, {dateStyle:'medium'});
      if (record.status !== 'active' || !record.source_event_ids.includes(item.event_id) ||
        start > item.timestamp || end < item.timestamp || record.title_correction_status !== 'uncorrected') {
        setLine(t('timeline.curate.unavailable'));
      } else {
        setLine(asDate(start) === asDate(end) ? t('timeline.album.noLink') :
          t('timeline.album.link', {from:asDate(start), until:asDate(end)}));
      }
    } catch {
      if (current()) setLine(t('timeline.curate.unavailable'));
    } finally {
      if (current()) setPending(false);
    }
  });
  return <div className="mt-2 text-[13px] leading-6 text-muted-foreground">
    <button type="button" disabled={pending} aria-expanded={!!line} onClick={expand}
      className="inline-flex items-center gap-1 hover:text-foreground">
      {t('timeline.album.bridge')}<ChevronDown aria-hidden="true" className={cn('size-3', line && 'rotate-180')}/>
    </button>
    {line && <div className="mt-1 border-l border-border pl-3">
      <p>{line}</p>
      <button type="button" className="text-primary hover:underline" onClick={() => onExperience(key,item.event_id)}>
        {t('timeline.find.openExperience')}
      </button>
      {line !== t('timeline.album.noLink') && line !== t('timeline.curate.unavailable') &&
        <div className="flex flex-wrap gap-2">
          {['useful','redundant','misleading'].map(value => <button type="button" key={value}
            className="hover:underline aria-pressed:font-semibold aria-pressed:text-primary" aria-pressed={rating===value}
            onClick={() => setRating(rating === value ? '' : value)}>{t('timeline.album.'+value)}</button>)}
        </div>}
    </div>}
  </div>;
}

export function AlbumClips({items, timezone, photos, onOriginal, onMoment, onExperience, less, disabled, allowBridge}: Props) {
  const {t, i18n} = useTranslation('app');
  const [reflecting, setReflecting] = useState<Set<string>>(new Set());
  const [sealing, setSealing] = useState<string>();
  const target = items.find(item => item.event_id === sealing);
  return <>
    {target && <SealDialog eventId={target.event_id} source={target.source}
      onCancel={() => setSealing(undefined)} onSealed={() => setSealing(undefined)}/>}
    <ol className="divide-y divide-border/55">
    {items.map(item => {
      const id = item.event_id;
      const date = new Date(item.timestamp * 1000);
      const day = date.toLocaleDateString(i18n.language, {timeZone:timezone,month:'short',day:'numeric',weekday:'short'});
      const source = item.source === 'history_import' ? t('timeline.album.imported') :
        observationLabel(item.source,item.timestamp,t);
      const image = item.photo;
      const show = image?.connection_id && !photos.suspended && !photos.failed.has(image.asset_ref)
        && photos.permissions.has(sourceKey(image.source, image.connection_id));
      if (image && !show && !photos.failed.has(image.asset_ref)) return null;
      const owner = ['note','words','saved'].includes(item.kind) || item.source === 'chat';
      return <li key={id} className="relative grid items-start gap-x-5 gap-y-3 py-6 sm:grid-cols-[8rem_minmax(0,1fr)_2rem]">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 pr-8 text-[13px] text-muted-foreground sm:block sm:pr-0">
          <button type="button" id={'review-date-'+id} className="font-medium text-foreground/85 hover:underline"
            onClick={() => onMoment(item.timestamp,id)}>{day}</button>
          <div className="flex items-center gap-1.5 text-xs sm:mt-1.5">
            <SourceIcon sourceType={item.source} className="size-3.5"/>
            <span>{source}</span>
            {item.kind === 'saved' && <Bookmark className="size-3.5 fill-current" aria-label={t('timeline.album.kept')}/>}
          </div>
        </div>
        <div className="min-w-0">
          <button type="button" id={'review-original-'+id} onClick={() => onOriginal(id)}
            className="group block w-full rounded-md text-left focus-visible:ring-2 focus-visible:ring-ring">
            {image && show && <TimelineImage asset={image.asset_ref} size={640} fail={photos.fail}
              alt={t('timeline.album.photo',{day})} className="mb-3 max-h-80 max-w-full rounded-lg object-contain"/>}
            <span className={cn('block wrap-anywhere group-hover:text-primary',owner ?
              'font-editorial text-[19px] leading-[1.75] sm:text-[21px]' : 'text-base leading-7')}>
              {item.text || t('timeline.album.photo',{day})}
            </span>
            <span className="sr-only">{t('timeline.album.original')}</span>
          </button>
          {item.cue && <AlbumCue cue={item.cue} timezone={timezone} onOriginal={onOriginal}/>}
          {item.experience_id && (allowBridge ? <Bridge item={item} onExperience={onExperience}/> :
            <button type="button" className="mt-2 text-[13px] text-muted-foreground hover:underline"
              id={'review-story-'+id} onClick={() => item.experience_id && onExperience(item.experience_id,id)}>
              {t('timeline.find.openExperience')}
            </button>)}
          {reflecting.has(id) && <Reflections anchor={id} onOriginal={onOriginal}
            onClose={() => setReflecting(current => { const next = new Set(current); next.delete(id); return next; })}/>}
        </div>
        <OriginalMenu day={day} disabled={disabled} className="absolute right-0 top-5 sm:static"
          open={() => onOriginal(id)} less={() => less(id)} seal={() => setSealing(id)}
          reflect={!reflecting.has(id) && item.timestamp <= Date.now() / 1000
            ? () => setReflecting(current => new Set(current).add(id)) : undefined}/>
      </li>;
    })}
    </ol>
  </>;
}
