import { TimelineImage } from '@/components/media/TimelineImage';
import { useTranslation } from 'react-i18next';
import type { ExperienceDetail } from '@/api/modules/timelineExperiences';
import { titleOf } from './Common';
import { experienceDates } from './dates';
import { ExperienceHeader, experienceHeaderCoverClass } from './reading';
import { PhotoButton } from './photos/ReaderPhoto';
import { photoKey, type ExperiencePhotos } from './photos/useExperiencePhotos';

export function ExperienceHero({item, photos}: {item: ExperienceDetail; photos: ExperiencePhotos}) {
  const {t, i18n} = useTranslation('app');
  const image = photos.cover(item);
  const progress = item.status === 'hidden' ? 'hidden' : item.progress;
  const presentation = {
    className: experienceHeaderCoverClass,
    style: image?.side ? { objectFit: 'contain' as const } : { objectPosition: image?.objectPosition },
    onLoad: (event: React.SyntheticEvent<HTMLImageElement>) => image?.measure(event.currentTarget),
  };
  const cover = image && (image.photo
    ? <PhotoButton key={photoKey(image.photo)} item={item} photo={image.photo} fail={photos.fail} cover={presentation}/>
    : <TimelineImage asset={image.asset} size={1280} fail={photos.fail} {...presentation}/>);
  return <ExperienceHeader title={titleOf(item, t('timeline.curate.untitled'))} cover={cover} side={image?.side} meta={<>
    <time>{experienceDates(item.time_start, item.time_end, i18n.language)}</time>
    <span className="text-primary">{t(`timeline.curate.filters.${progress}`)}</span>
    {item.title_correction_status !== 'uncorrected' && <span>{t(`timeline.find.${item.title_correction_status}`)}</span>}
  </>}>
    {item.user_note && <blockquote className="mt-4 whitespace-pre-wrap border-l-2 border-primary/40 pl-4 text-sm leading-7 wrap-anywhere">
      <span className="mb-1 block text-xs text-muted-foreground">{t('timeline.curate.note')}</span>
      {item.user_note}
    </blockquote>}
  </ExperienceHeader>;
}
