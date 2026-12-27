import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import {
  ExperiencePhotoGroup, ExperiencePhotoViewer, experienceListCoverClass, experiencePhotoClass, experiencePreviewClass,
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

const covers = new Map([
  ['journey', '1123-0844'], ['atlas', '1124-1652'], ['seat', '1026-1214'], ['tin', '1119-2048'],
]);

export function ExperienceCover({ item }: { item: DemoExperience }) {
  const cover = covers.get(item.id);
  if (!cover || !item.chapters.some(chapter => chapter.refs.includes(cover))) return null;
  const photo = photos.get(cover);
  return photo && <img src={photo.src} alt="" loading="lazy" decoding="async" className={experienceListCoverClass} />;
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

type PreviewProps = { id: string; src: string } & (
  { record: PhotoRecord; grid?: boolean; visit?: never } | { record?: never; grid?: never; visit: PhotoVisit }
);

function Preview({ id, src, record, grid, visit }: PreviewProps) {
  const { t } = useTranslation('demoReader');
  const alt = t(`photos.alt.${id}`);
  const trigger = (
    <Button type="button" variant="ghost" data-demo-photo={id} aria-label={t('photos.preview', { alt })}
      className={cn('h-auto cursor-zoom-in overflow-hidden p-0 hover:ring-2 hover:ring-ring/60',
        grid ? 'aspect-4/3 w-full' : record ? 'my-1 mr-2 w-12 shrink-0' : 'rounded-lg')}>
      <img src={src} loading="lazy" decoding="async" width={1100} height={825}
        className={record ? 'aspect-4/3 w-full object-cover' : experiencePhotoClass} alt="" />
    </Button>
  );
  return (
    <ExperiencePhotoViewer trigger={trigger} title={t('photos.title')} description={t('photos.note')}
      meta={record ? <Caption record={record} /> : <ChapterCaption id={id} visit={visit} />}
      actions={visit && <DialogClose asChild>
        <Button variant="ghost" size="sm" onClick={() => visit.openEvidence([id])}>{t('photos.original')}</Button>
      </DialogClose>}>
      <img src={src} alt={alt} className={experiencePreviewClass} />
    </ExperiencePhotoViewer>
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
