import { PhotoViewer, photoPreviewClass } from '@/components/media/PhotoViewer';
import { useState } from 'react';
import { TimelineImage, type ImagePresentation } from '@/components/media/TimelineImage';
import { useTranslation } from 'react-i18next';
import type { Experience, ExperienceImage } from '@/api/modules/timelineExperiences';
import { MemoryEvidenceButton } from '@/components/memory/evidence/MemoryEvidenceButton';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { OriginalDayLink } from '../Common';
import {
  ExperiencePhotoGroup, experiencePhotoClass,
} from '../reading';
import { photoKey, type ExperiencePhotos } from './useExperiencePhotos';

export function photoDate(photo: ExperienceImage, language: string) {
  return new Date(photo.timestamp * 1000).toLocaleString(language, {dateStyle: 'medium', timeStyle: 'short'});
}

export function PhotoButton({ item, photo, fail, cover }: {
  item: Experience; photo: ExperienceImage; fail: ExperiencePhotos['fail']; cover?: ImagePresentation;
}) {
  const { t, i18n } = useTranslation('app');
  const date = photoDate(photo, i18n.language);
  const label = t('timeline.readExperience.photos.enlarge', { date });
  // Reserve the chapter thumbnail's footprint while its ticket is being rechecked.
  // The reader must not jump when the original pixels are removed.
  const [frame, setFrame] = useState<{ width: number; aspectRatio: string }>();
  const measure: ImagePresentation['onLoad'] = ({ currentTarget }) => {
    const { offsetWidth: width, offsetHeight: height } = currentTarget;
    if (width && height) setFrame({ width, aspectRatio: width + ' / ' + height });
  };
  return <PhotoViewer title={date} meta={photo.location} actions={
    <div className="flex items-center gap-4">
      <MemoryEvidenceButton label={t('timeline.find.original')} target={{title:date, eventIds:[photo.event_id]}}/>
      <OriginalDayLink item={item} record={photo}/>
    </div>
  } trigger={
    <Button variant="ghost" aria-label={label} style={frame}
      className={cn('h-auto cursor-zoom-in rounded-lg p-0', cover && 'size-full rounded-[inherit]')}>
      <TimelineImage asset={photo.asset_ref} size={cover ? 1280 : 640} fail={fail}
        className={experiencePhotoClass} onLoad={measure} {...cover}/>
    </Button>
  }>
    <TimelineImage asset={photo.asset_ref} className={photoPreviewClass} alt={label} fail={fail}/>
  </PhotoViewer>;
}

export function ChapterPhotos({ item, selection, fail }: {
  item: Experience; selection: ReturnType<ExperiencePhotos['selection']>; fail: ExperiencePhotos['fail'];
}) {
  const { t } = useTranslation('app');
  const [expanded, setExpanded] = useState(false);
  const { inline, gallery } = selection;
  const more = gallery.filter(photo => !inline.includes(photo));
  const button = (photo: ExperienceImage) =>
    <PhotoButton item={item} key={photoKey(photo)} photo={photo} fail={fail}/>;
  return <ExperiencePhotoGroup more={more.length > 0 && <>
    <Button variant="ghost" size="sm" className="px-0 text-xs" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
      {t(expanded ? 'timeline.readExperience.photos.less' : 'timeline.readExperience.photos.more', {count: more.length})}
    </Button>
    {expanded && <div className="flex flex-wrap gap-2 [&>button]:min-w-0 [&>button]:max-w-[208px]">{more.map(button)}</div>}
  </>}>{inline.map(button)}</ExperiencePhotoGroup>;
}
