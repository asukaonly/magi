import { useTranslation } from 'react-i18next';
import { ProtectedImage } from '@/components/media/ProtectedImage';
import type { ExperienceDetail } from '@/api/modules/timelineExperiences';
import { resolveTimelineAssetUrl } from '@/utils/timelineAssetUrl';
import { titleOf } from './Common';
import { experienceDates } from './dates';

export function ExperienceHero({item}: {item: ExperienceDetail}) {
  const {t, i18n} = useTranslation('app');
  const cover = resolveTimelineAssetUrl(item.user_cover_asset_ref);
  const progress = item.status === 'hidden' ? 'hidden' : item.progress;
  return <header className="flex flex-col-reverse gap-5 sm:flex-row sm:items-center sm:justify-between" data-testid="experience-cover-hero">
    <div className="min-w-0 flex-1">
      <h1 className="text-2xl font-semibold leading-tight wrap-anywhere sm:text-3xl">
        {titleOf(item, t('timeline.curate.untitled'))}
      </h1>
      <div className="mt-2 flex flex-wrap items-center gap-3 text-sm text-muted-foreground">
        <time>{experienceDates(item.time_start, item.time_end, i18n.language)}</time>
        <span className="text-primary">{t(`timeline.curate.filters.${progress}`)}</span>
        {item.title_correction_status !== 'uncorrected' &&
          <span>{t(`timeline.find.${item.title_correction_status}`)}</span>}
      </div>
      {item.user_note && <blockquote className="mt-5 whitespace-pre-wrap border-l-2 border-primary/40 pl-4 text-base leading-7 wrap-anywhere">
        <span className="mb-1 block text-xs text-muted-foreground">{t('timeline.curate.note')}</span>
        {item.user_note}
      </blockquote>}
    </div>
    {cover && <ProtectedImage src={cover} eager alt="" className="h-36 w-full shrink-0 rounded-lg object-cover sm:h-40 sm:w-56"/>}
  </header>;
}
