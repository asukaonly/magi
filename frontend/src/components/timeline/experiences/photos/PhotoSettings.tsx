import { TimelineImage } from '@/components/media/TimelineImage';
import { useState } from 'react';
import { Check, Images } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { ExperienceDetail, ExperienceImage } from '@/api/modules/timelineExperiences';
import { Button } from '@/components/ui/button';
import { SegmentedControl } from '@/components/ui/segmented-control';
import { Sheet, SheetBody, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger } from '@/components/ui/sheet';
import { Switch } from '@/components/ui/switch';
import { sourceKey } from './usePhotoAccounts';
import { photoDate } from './ReaderPhoto';
import { coverPositions, photoKey, slotFor, type ExperiencePhotos, type PhotoSlot } from './useExperiencePhotos';

const prefix = 'timeline.readExperience.photos';

export function PhotoPermissions({ photos, candidates }: {
  photos: ExperiencePhotos; candidates?: Pick<ExperienceImage, 'source' | 'connection_id'>[];
}) {
  const { t } = useTranslation('app');
  const connections = new Map<string, {source: string; connection: string}>();
  if (candidates) {
    for (const { source, connection_id } of candidates) {
      if (connection_id) connections.set(sourceKey(source, connection_id), {source, connection: connection_id});
    }
  } else {
    for (const s of photos.sources) connections.set(sourceKey(s.source, s.connection), s);
  }
  if (!connections.size) return null;
  return <div className="space-y-2">
    <p className="text-xs leading-5 text-muted-foreground">{t(`${prefix}.scope`)}</p>
    {Array.from(connections, ([key, source]) => {
      const account = photos.accounts.get(key);
      const active = photos.permissions.has(key);
      const saved = photos.sources.some(s => sourceKey(s.source, s.connection) === key);
      const name = account?.label || source.connection;
      const toggle = (enabled: boolean) => photos.permit(source.source, source.connection, enabled);
      return <div key={key} className="flex flex-wrap items-center justify-between gap-2 py-1 text-sm">
        <label className="flex min-w-0 flex-1 items-center justify-between gap-3">
          <span className="wrap-anywhere">{t(`${prefix}.permission`, { source: name })}</span>
          <Switch checked={active} disabled={!active && (!account?.binding || photos.suspended)} onCheckedChange={toggle}/>
        </label>
        {saved && !active && <Button size="xs" variant="outline" onClick={() => toggle(false)}>
          {t(`${prefix}.revoke`)}
        </Button>}
        {(!account?.binding || (saved && !active)) && <p className="w-full text-xs text-muted-foreground">
          {t(photos.suspended ? 'common.loading' : account?.binding ? `${prefix}.changed` : `${prefix}.disconnected`)}
        </p>}
      </div>;
    })}
  </div>;
}

type SettingsProps = { item: ExperienceDetail; photos: ExperiencePhotos };

function CoverFraming({ item, photos }: SettingsProps) {
  const { t } = useTranslation('app');
  const cover = photos.cover(item);
  if (!cover || cover.wide === false) return null;
  return <div className="space-y-2">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <span className="text-xs text-muted-foreground">{t(`${prefix}.framing`)}</span>
      <SegmentedControl size="sm" label={t(`${prefix}.framing`)} value={cover.position} onChange={cover.frame}
        options={coverPositions.map(value => ({ value, label: t(`${prefix}.position.${value}`) }))}/>
    </div>
    <TimelineImage asset={cover.asset} size={1280} fail={photos.fail} onLoad={event => cover.measure(event.currentTarget)}
      className={cover.side ? 'ml-auto aspect-4/3 w-[34%] rounded-lg object-contain' : 'aspect-[3.75] w-full rounded-lg object-cover'}
      style={{ objectPosition: cover.objectPosition }}/>
  </div>;
}

export function PhotoSettings({item, photos}: SettingsProps) {
  const { t } = useTranslation('app');
  const titles = new Map(item.chapters.map(c => [c.chapter_id, c.title]));
  if (!item.cover_candidates?.length && !item.user_cover_asset_ref) return null;
  return <Sheet>
    <SheetTrigger asChild>
      <Button variant="ghost" size="sm"><Images size={15}/>{t(`${prefix}.settings`)}</Button>
    </SheetTrigger>
    <SheetContent>
      <SheetHeader>
        <SheetTitle>{t(`${prefix}.settings`)}</SheetTitle>
        <SheetDescription>{t(`${prefix}.description`)}</SheetDescription>
      </SheetHeader>
      <SheetBody className="space-y-5">
        <PhotoPermissions photos={photos} candidates={item.cover_candidates ?? []}/>
        {photos.failed.size > 0 && <div role="status" className="text-sm text-muted-foreground">
          {t(`${prefix}.unavailable`)}
          <Button variant="ghost" size="sm" onClick={photos.retry}>{t('timeline.review.retry')}</Button>
        </div>}
        <Picker item={item} photos={photos} slot="cover" title={t(`${prefix}.cover`)} images={item.cover_candidates}/>
        <CoverFraming item={item} photos={photos}/>
        {item.reading_sections.map(group => group.images?.length ?
          <Picker key={slotFor(group.chapter_id)} item={item} photos={photos}
            slot={slotFor(group.chapter_id)} images={group.images}
            title={group.chapter_id ? titles.get(group.chapter_id) : t(`${prefix}.unassigned`)}/> : null)}
      </SheetBody>
    </SheetContent>
  </Sheet>;
}

function Picker({ photos, item, slot, images, title }: SettingsProps & {
  slot: PhotoSlot; images?: ExperienceImage[]; title?: string;
}) {
  const { t, i18n } = useTranslation('app');
  const [limit, setLimit] = useState(12);
  const { choice, options } = photos.selection(item, slot, images);
  const upload = slot === 'cover' && item.user_cover_asset_ref;
  if (!upload && !options.length && !choice) return null;
  const mode = (selected: string | undefined, label: string) =>
    <Button size="xs" variant={choice === selected ? 'secondary' : 'ghost'} aria-pressed={choice === selected}
      onClick={() => photos.select(item, slot, selected)}>{label}</Button>;
  return <section aria-label={title} className="space-y-3 border-t border-border/60 pt-4">
    <header className="flex flex-wrap items-center gap-2">
      <h3 className="mr-auto text-sm font-medium wrap-anywhere">{title}</h3>
      {upload && mode(undefined, t(`${prefix}.uploaded`))}
      {mode(upload ? 'auto' : undefined, t(`${prefix}.auto`))}
      {mode('hidden', t(`${prefix}.hidden`))}
    </header>
    {options.length > 0 && <div className="grid grid-cols-3 gap-2">
      {options.slice(0, limit).map(photo => {
        const key = photoKey(photo);
        const date = photoDate(photo, i18n.language);
        return <Button key={key} variant="ghost" aria-pressed={choice === key}
          aria-label={t(`${prefix}.select`, { date, location: photo.location ?? '' })}
          onClick={() => photos.select(item, slot, key)} className="relative aspect-4/3 h-auto overflow-hidden p-0">
          <TimelineImage size={256} asset={photo.asset_ref} className="size-full object-cover" fail={photos.fail}/>
          {choice === key && <Check aria-hidden className="absolute right-1 top-1 size-5 rounded-full bg-primary p-1 text-primary-foreground"/>}
        </Button>;
      })}
    </div>}
    {options.length > limit && <Button size="xs" variant="ghost" onClick={() => setLimit(limit + 24)}>
      {t('timeline.find.more')}
    </Button>}
  </section>;
}
