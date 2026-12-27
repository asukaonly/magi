import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from '@/components/ui/dialog';
import { cn } from '@/lib/utils';
import type { DemoExperience } from '@/runtime/demo/contracts';

// Only bundled artwork is addressable. Record IDs never become media requests.
const files = import.meta.glob<string>('../../assets/demo/cheng/*.webp', {
  eager: true, query: '?url', import: 'default',
});
const photos = new Map(Object.entries(files).map(([path, src]) => {
  const id = path.slice(path.lastIndexOf('/') + 1, -'.webp'.length);
  return [id, { id, src }] as const;
}));

const covers = new Map([
  ['journey', '1123-0844'], ['atlas', '1124-1652'], ['seat', '1026-1214'], ['tin', '1119-2048'],
]);

export function ExperienceCover({ item }: { item: DemoExperience }) {
  const cover = covers.get(item.id);
  if (!cover || !item.chapters.some(chapter => chapter.refs.includes(cover))) return null;
  const photo = photos.get(cover);
  return photo && <img src={photo.src} alt="" loading="lazy" decoding="async"
    className="aspect-4/3 w-20 shrink-0 rounded-lg object-cover sm:w-32" />;
}

function Preview({ id, src, thumbnail = false }: { id: string; src: string; thumbnail?: boolean }) {
  const { t } = useTranslation('demoReader');
  const alt = t(`photos.alt.${id}`);
  return <Dialog>
    <DialogTrigger asChild>
      <Button type="button" variant="ghost" data-demo-photo={id} aria-label={t('photos.preview', { alt })}
        className={cn('h-auto cursor-zoom-in overflow-hidden p-0 hover:ring-2 hover:ring-ring/60',
          thumbnail ? 'my-1 mr-2 w-12 shrink-0' : 'w-full rounded-lg')}>
        <img src={src} loading="lazy" decoding="async" className="aspect-4/3 w-full object-cover" alt="" />
      </Button>
    </DialogTrigger>
    <DialogContent className="max-h-[95dvh] max-w-4xl overflow-auto p-3">
      <div className="flex min-h-10 flex-wrap items-center gap-x-3 gap-y-1 pb-2 pl-2 pr-12">
        <DialogTitle className="text-sm">{t('photos.title')}</DialogTitle>
        <DialogDescription className="text-xs">{t('photos.note')}</DialogDescription>
      </div>
      <img src={src} alt={alt} className="mx-auto max-h-[calc(95dvh-5rem)] rounded-lg object-contain" />
    </DialogContent>
  </Dialog>;
}

export function RecordPhoto({ id }: { id: string }) {
  const photo = photos.get(id);
  return photo && <Preview {...photo} thumbnail />;
}

export function ChapterPhotos({ ids }: { ids: string[] }) {
  const images = ids.flatMap(id => photos.get(id) ?? []);
  if (!images.length) return null;
  return <div className={cn('grid gap-2 py-1', images.length === 1 ? 'max-w-xs' : 'grid-cols-2')}>
    {images.map(photo => <Preview key={photo.id} {...photo} />)}
  </div>;
}
