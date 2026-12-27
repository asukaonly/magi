import { type ImgHTMLAttributes, useCallback, useEffect, useState, useSyncExternalStore } from 'react';
import { useTranslation } from 'react-i18next';
import type { Experience, ExperienceImage } from '@/api/modules/timelineExperiences';
import { invalidatePrivateResourceUrl } from '@/api/modules/privateResources';
import { ProtectedImage } from '@/components/media/ProtectedImage';
import { MemoryEvidenceButton } from '@/components/memory/evidence/MemoryEvidenceButton';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { resolveTimelineAssetUrl } from '@/utils/timelineAssetUrl';
import { OriginalDayLink } from '../Common';
import {
  ExperiencePhotoViewer, ExperiencePhotoGroup, experiencePreviewClass, experiencePhotoClass,
} from '../reading';
import { photoKey, type ExperiencePhotos } from './useExperiencePhotos';

const mounts = new Map<string, number>();

// An OS permission can change while this window is in the background, without a center event.
const sourceListeners = new Set<() => void>();
let sourceRevision = 0;
function recheckSources() {
  for (const asset_ref of mounts.keys()) {
    if (asset_ref.includes('source-object://')) invalidatePrivateResourceUrl({kind:'timeline_asset', asset_ref});
  }
  sourceRevision++;
  sourceListeners.forEach(notify => notify());
}
function subscribeSources(notify: () => void) {
  if (!sourceListeners.size) window.addEventListener('focus', recheckSources);
  sourceListeners.add(notify);
  return () => {
    sourceListeners.delete(notify);
    if (!sourceListeners.size) window.removeEventListener('focus', recheckSources);
  };
}

type ImagePresentation = Pick<ImgHTMLAttributes<HTMLImageElement>, 'onLoad' | 'style'> & { className: string };
export function ReaderPhoto({ asset, size, alt = '', fail, ...presentation }: ImagePresentation & {
  asset: string; size?: 256 | 640 | 1280; alt?: string; fail: ExperiencePhotos['fail'];
}) {
  const ref = size ? `thumbnail://${size}/${asset}` : asset;
  const url = resolveTimelineAssetUrl(ref);
  const revision = useSyncExternalStore(subscribeSources, () => asset.startsWith('source-object://') ? sourceRevision : 0);
  const unavailable = useCallback(() => fail(asset), [asset, fail]);
  // List, header, picker and chapter may share a ticket. Drop it with the last consumer.
  useEffect(() => {
    mounts.set(ref, (mounts.get(ref) ?? 0) + 1);
    return () => {
      const count = (mounts.get(ref) ?? 1) - 1;
      if (count > 0) mounts.set(ref, count);
      else {
        mounts.delete(ref);
        invalidatePrivateResourceUrl({kind: 'timeline_asset', asset_ref: ref});
      }
    };
  }, [ref]);
  return url ? <ProtectedImage key={revision + ref} src={url} alt={alt} {...presentation} eager={!size}
    onError={unavailable} onProtectedAccessError={unavailable}/> : null;
}

export function photoDate(photo: ExperienceImage, language: string) {
  return new Date(photo.timestamp * 1000).toLocaleString(language, {dateStyle: 'medium', timeStyle: 'short'});
}

export function PhotoButton({ item, photo, fail, cover }: {
  item: Experience; photo: ExperienceImage; fail: ExperiencePhotos['fail']; cover?: ImagePresentation;
}) {
  const { t, i18n } = useTranslation('app');
  const date = photoDate(photo, i18n.language);
  const label = t('timeline.readExperience.photos.enlarge', { date });
  return <ExperiencePhotoViewer title={date} meta={photo.location} actions={
    <div className="flex items-center gap-4">
      <MemoryEvidenceButton compact label={t('timeline.find.original')} target={{title:date, eventIds:[photo.event_id]}}/>
      <OriginalDayLink item={item} record={photo}/>
    </div>
  } trigger={
    <Button variant="ghost" aria-label={label}
      className={cn('h-auto cursor-zoom-in rounded-lg p-0', cover && 'size-full rounded-[inherit]')}>
      <ReaderPhoto asset={photo.asset_ref} size={cover ? 1280 : 640} fail={fail}
        className={experiencePhotoClass} {...cover}/>
    </Button>
  }>
    <ReaderPhoto asset={photo.asset_ref} className={experiencePreviewClass} alt={label} fail={fail}/>
  </ExperiencePhotoViewer>;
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
