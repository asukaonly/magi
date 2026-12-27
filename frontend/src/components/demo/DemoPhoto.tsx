import { PhotoViewer, photoPreviewClass } from '@/components/media/PhotoViewer';
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import {
  ExperiencePhotoGroup, experienceHeaderCoverClass, experienceListCoverClass,
  experiencePhotoClass,
} from '@/components/timeline/experiences/reading';
import { Button } from '@/components/ui/button';
import { DialogClose } from '@/components/ui/dialog';
import { cn } from '@/lib/utils';
import type { DemoExperience, DemoRecord } from '@/runtime/demo/contracts';
import { evidenceKey } from './readerQueries';
import type { ReaderProps } from './visit';

// Only bundled artwork is addressable. Record IDs never become media requests.
const files = import.meta.glob<string>('../../assets/demo/cheng/*.webp', {
  eager: true, query: '?url', import: 'default',
});
const photos = new Map(Object.entries(files).map(([path, src]) => {
  const id = path.slice(path.lastIndexOf('/') + 1, -'.webp'.length);
  return [id, { id, src }] as const;
}));

export function hasRecordPhoto(id: string) {
  return photos.has(id);
}

/** Non-interactive artwork for the opening story, never a device photo. */
export function StoryPhoto({ id, className }: { id: string; className?: string }) {
  const { t } = useTranslation('demoReader');
  const [failed, setFailed] = useState<string>();
  const photo = photos.get(id);
  if (!photo || failed === id) return null;
  return <img src={photo.src} width={1100} height={825} alt={t(`photos.alt.${id}`)}
    onError={() => setFailed(id)} className={cn('rounded-lg object-cover', className)} />;
}

type Framing = number | 'side';
const covers = new Map<string, { id: string; framing: Framing }>([
  ['journey', { id: '1123-0844', framing: 50 }],
  ['atlas', { id: '1124-1652', framing: 45 }],
  ['seat', { id: '1026-1214', framing: 63 }],
  ['tin', { id: '1119-2048', framing: 'side' }],
]);

function useMemberCover(item: DemoExperience) {
  const [failed, setFailed] = useState<string>();
  const cover = covers.get(item.id);
  if (!cover || cover.id === failed || !item.chapters.some(chapter => chapter.refs.includes(cover.id))) return;
  const photo = photos.get(cover.id);
  return photo && { ...photo, framing: cover.framing, onError: () => setFailed(photo.id) };
}

export function ExperienceCover({ item }: { item: DemoExperience }) {
  const photo = useMemberCover(item);
  return photo && <img src={photo.src} alt="" loading="lazy" decoding="async" onError={photo.onError}
    className={experienceListCoverClass} />;
}

export function useReadingCover(item: DemoExperience, visit: PhotoVisit) {
  const photo = useMemberCover(item);
  return { side: photo?.framing === 'side', cover: photo && <Preview {...photo} visit={visit} /> };
}

type PhotoRecord = Extract<DemoRecord, { source: 'photo' }>;
interface PhotoVisit {
  client: Pick<ReaderProps['client'], 'evidence'>;
  openEvidence: ReaderProps['openEvidence'];
}

function Caption({ record: { at, place } }: { record: PhotoRecord }) {
  return <>
    <time dateTime={at} className="tabular-nums">{at.slice(5, 10).replace('-', '/')} {at.slice(11, 16)}</time>
    {place && <span className="ml-3">{place}</span>}
  </>;
}

// Mounted only when the preview opens. Use the visit's original, never the illustration or its filename.
function ChapterCaption({ id, visit }: { id: string; visit: PhotoVisit }) {
  const { data } = useQuery({
    queryKey: evidenceKey([id]),
    queryFn: ({ signal }) => visit.client.evidence([id], signal),
    retry: false,
  });
  const record = data?.records.find(row => row.id === id);
  return record?.source === 'photo' && <Caption record={record} />;
}

type PreviewProps = { id: string; src: string; onError?: () => void } & (
  { record: PhotoRecord; grid?: boolean; visit?: never; framing?: never }
  | { record?: never; grid?: never; visit: PhotoVisit; framing?: Framing }
);

function Preview({ id, src, record, grid, visit, framing, onError }: PreviewProps) {
  const { t } = useTranslation('demoReader');
  const alt = t(`photos.alt.${id}`);
  const header = framing !== undefined;
  const trigger = (
    <Button type="button" variant="ghost" data-demo-photo={!header ? id : undefined} data-demo-cover={header ? id : undefined}
      aria-label={t('photos.preview', { alt })}
      className={cn('h-auto cursor-zoom-in overflow-hidden p-0 hover:ring-2 hover:ring-ring/60',
        header ? 'size-full rounded-[inherit]' : grid ? 'aspect-4/3 w-full' : record ? 'my-1 w-12 shrink-0' : 'rounded-lg')}>
      <img src={src} loading="lazy" decoding="async" width={1100} height={825}
        className={header ? experienceHeaderCoverClass : record ? 'aspect-4/3 w-full object-cover' : experiencePhotoClass}
        style={framing === 'side' ? { objectFit: 'contain' } : header ? { objectPosition: `50% ${framing}%` } : undefined}
        onError={onError} alt="" />
    </Button>
  );
  return (
    <PhotoViewer trigger={trigger} title={t('photos.title')} description={t('photos.note')}
      meta={record ? <Caption record={record} /> : <ChapterCaption id={id} visit={visit} />}
      actions={visit && <DialogClose asChild>
        <Button variant="ghost" size="sm" onClick={() => visit.openEvidence([id])}>{t('photos.original')}</Button>
      </DialogClose>}>
      <img src={src} alt={alt} className={photoPreviewClass} />
    </PhotoViewer>
  );
}

export function RecordPhoto({ record, grid }: { record: PhotoRecord; grid?: boolean }) {
  const photo = photos.get(record.id);
  return photo && <Preview {...photo} record={record} grid={grid} />;
}

export function ChapterPhotos({ ids, visit }: { ids: string[]; visit: PhotoVisit }) {
  const { t } = useTranslation('demoReader');
  const images = [...new Set(ids)].flatMap(id => photos.get(id) ?? []);
  if (!images.length) return null;
  const more = images.slice(2).map(photo => photo.id);
  return (
    <ExperiencePhotoGroup more={more.length > 0 && (
      <Button variant="ghost" size="xs" onClick={() => visit.openEvidence(more)}>
        {t('photos.more', { count: more.length })}
      </Button>
    )}>
      {images.slice(0, 2).map(photo => <Preview key={photo.id} {...photo} visit={visit} />)}
    </ExperiencePhotoGroup>
  );
}
