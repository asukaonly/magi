import { useTranslation } from 'react-i18next';
import type { ExperienceDetail } from '@/api/modules/timelineExperiences';
import { titleOf } from './Common';
import { experienceDates } from './dates';
import { ExperienceHeader, experienceHeaderCoverClass } from './reading';
import { PhotoButton, ReaderPhoto } from './photos/ReaderPhoto';
import { photoKey, slotFor, type ExperiencePhotos } from './photos/useExperiencePhotos';

export function ExperienceHero({item, photos}: {item: ExperienceDetail; photos: ExperiencePhotos}) {
  const {t, i18n} = useTranslation('app');
  const {custom, choice, inline: [photo]} = photos.selection(item, 'cover', item.cover_candidates);
  const first = item.reading_sections[0];
  const repeated = photo && (!choice || choice === 'auto') && first &&
    photos.selection(item, slotFor(first.chapter_id), first.images).inline.some(image => image.asset_ref === photo.asset_ref);
  const progress = item.status === 'hidden' ? 'hidden' : item.progress;
  const cover = custom ? <ReaderPhoto asset={custom} size={640} className={experienceHeaderCoverClass} fail={photos.fail}/>
    : photo && !repeated && <PhotoButton key={photoKey(photo)} item={item} photo={photo} fail={photos.fail} coverClass={experienceHeaderCoverClass}/>;
  return <ExperienceHeader title={titleOf(item, t('timeline.curate.untitled'))} cover={cover} meta={<>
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
