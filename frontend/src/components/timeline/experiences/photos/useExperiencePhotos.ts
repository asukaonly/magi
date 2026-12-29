import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { z } from 'zod';
import type { Experience, ExperienceDetail, ExperienceImage } from '@/api/modules/timelineExperiences';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { centerLocalStorage, centerStorageKey } from '@/runtime/center-storage';
import { getRuntimeConfig } from '@/runtime/config';
import { sourceKey, usePhotoAccounts, type PhotoOwner } from './usePhotoAccounts';

export const coverPositions = ['top', 'upper', 'center', 'lower', 'bottom', 'side'] as const;
type CoverPosition = typeof coverPositions[number];
const objectPositions: Record<CoverPosition, string> = {
  top: 'top', upper: '50% 35%', center: 'center', lower: '50% 65%', bottom: 'bottom', side: 'center',
};

// These are presentation choices for this device. A saved key is never used as an image URL.
const settings = z.object({
  // Experience-only grants cannot authorize the wider monthly surface.
  sources: z.array(z.object({
    source: z.string(), connection: z.string(), binding: z.string().min(1), scope: z.literal('timeline-v1'),
  })).catch([]),
  picks: z.array(z.object({
    experience: z.string(), slot: z.string(), key: z.string(),
    upload: z.string().nullable(),
  })),
  frames: z.array(z.object({
    experience: z.string(), asset: z.string(), position: z.enum(coverPositions),
  })).optional(),
});
type Preferences = z.infer<typeof settings>;

export type PhotoSlot = 'cover' | 'unassigned' | `chapter:${string}`;
export const slotFor = (id: string | null): PhotoSlot => id === null ? 'unassigned' : `chapter:${id}`;
export const photoKey = (photo: ExperienceImage) => JSON.stringify([photo.event_id, photo.asset_ref]);

const listeners = new Set<() => void>();
function subscribe(notify: () => void) {
  listeners.add(notify);
  window.addEventListener('storage', notify);
  return () => {
    listeners.delete(notify);
    window.removeEventListener('storage', notify);
  };
}
function read(key: string) {
  try { return centerLocalStorage().getItem(key); }
  catch { return null; }
}
function decode(snapshot: string | null): Preferences {
  if (snapshot) {
    try { return settings.parse(JSON.parse(snapshot)); }
    catch { /* An unreadable preference never grants access. */ }
  }
  return { sources: [], picks: [] };
}

export function useExperiencePhotos(owner?: PhotoOwner, mediaPending = false) {
  const { t } = useTranslation('app');
  const profile = getRuntimeConfig().profileId;
  const key = 'timeline.experiencePhotos.' + encodeURIComponent(profile ?? '');
  const scope = centerStorageKey(key);
  const snapshot = useSyncExternalStore(subscribe, () => read(key));
  const [failed, setFailed] = useState(() => new Set<string>());
  const retry = useCallback(() => setFailed(new Set()), []);
  useTimelineInvalidation(retry, { includePlugins: true });
  const fail = useCallback((ref: string) =>
    setFailed(previous => previous.has(ref) ? previous : new Set(previous).add(ref)), []);
  const { sources, picks, frames } = useMemo(() => decode(snapshot), [snapshot]);
  const [measurement, setMeasurement] = useState<{ asset: string; wide: boolean }>();
  const { accounts, suspended: checkingBinding, revision } = usePhotoAccounts(scope, owner);
  const suspended = checkingBinding || mediaPending;
  // Retry once on resume. Selection still enforces live membership and matching consent.
  useEffect(() => {
    if (revision < 0) return;
    setFailed(previous => previous.size
      ? new Set([...previous].filter(ref => !ref.startsWith('source-object://')))
      : previous);
  }, [revision]);
  const permissions = new Set<string>();
  for (const grant of sources) {
    const id = sourceKey(grant.source, grant.connection);
    if (grant.binding === accounts.get(id)?.binding) permissions.add(id);
  }
  const save = (update: (current: Preferences) => Preferences) => {
    if (scope !== centerStorageKey(key) || profile !== getRuntimeConfig().profileId) return;
    try {
      centerLocalStorage().setItem(key, JSON.stringify(update(decode(read(key)))));
    } catch {
      // If a preference cannot be replaced, retire any previously stored consent.
      try { centerLocalStorage().removeItem(key); } catch { /* Storage is unavailable. */ }
      toast.error(t('timeline.readExperience.photos.saveFailed'));
    }
    listeners.forEach(notify => notify());
  };
  const permit = (source: string, connection: string, allowed: boolean) => {
    const binding = accounts.get(sourceKey(source, connection))?.binding;
    if (allowed && (suspended || !binding)) return;
    save(current => {
      const keep = current.sources.filter(s => s.connection !== connection || s.source !== source);
      if (allowed && binding) keep.push({ source, connection, binding, scope: 'timeline-v1' });
      return { ...current, sources: keep };
    });
    retry();
  };
  const available = (images: ExperienceImage[] = []) => images.filter(photo =>
    !photo.connection_id || permissions.has(sourceKey(photo.source, photo.connection_id)));
  const select = (item: Experience, slot: PhotoSlot, choice?: string) => {
    const experience = item.experience_id;
    save(current => {
      const remaining = current.picks.filter(p => p.experience !== experience || p.slot !== slot);
      if (choice) remaining.push({ experience, slot, key: choice,
        upload: slot === 'cover' ? item.user_cover_asset_ref ?? null : null });
      return { ...current, picks: remaining };
    });
  };
  const forget = (experience: string) => save(current => ({
    ...current, picks: current.picks.filter(p => p.experience !== experience),
    frames: current.frames?.filter(frame => frame.experience !== experience),
  }));
  const selection = (item: Experience, slot: PhotoSlot, images?: ExperienceImage[]) => {
    const pool = available(images);
    const upload = slot === 'cover' ? item.user_cover_asset_ref ?? null : null;
    const choice = picks.find(p => p.experience === item.experience_id && p.slot === slot && p.upload === upload)?.key;
    const selected = pool.find(candidate => photoKey(candidate) === choice);
    const custom = upload && !choice ? upload : undefined;
    // Never silently replace a specific selection with an unrelated photo, or probe a whole library on error.
    const chosen = choice && choice !== 'auto' ? (selected ? [selected] : []) : custom ? [] : pool;
    const visible = (photo: ExperienceImage) => !failed.has(photo.asset_ref);
    const inline = chosen.slice(0, slot === 'cover' ? 1 : 2).filter(visible);
    return {
      choice, custom: custom && !failed.has(custom) ? custom : undefined, inline,
      gallery: chosen.filter(visible), options: pool.filter(visible),
    };
  };
  const cover = (item: Experience) => {
    const { custom, inline: [photo] } = selection(item, 'cover', item.cover_candidates);
    const asset = custom ?? photo?.asset_ref;
    if (!asset) return undefined;
    const experience = item.experience_id;
    const position = frames?.find(f => f.experience === experience && f.asset === asset)?.position ?? 'center';
    const wide = measurement?.asset === asset ? measurement.wide : undefined;
    const side = wide === false || position === 'side';
    const measure = ({ naturalWidth: width, naturalHeight: height }: HTMLImageElement) => {
      const ratio = width / height;
      setMeasurement({ asset, wide: width >= 640 && ratio >= 1.25 && ratio <= 3.8 });
    };
    const frame = (next: CoverPosition) => save(current => ({
      ...current, frames: [...(current.frames ?? []).filter(f => f.experience !== experience),
        { experience, asset, position: next }],
    }));
    return { asset, photo, side, wide, position, objectPosition: objectPositions[position], measure, frame };
  };
  const chapter = (item: ExperienceDetail, group: ExperienceDetail['reading_sections'][number]) => {
    const slot = slotFor(group.chapter_id);
    const selected = selection(item, slot, group.images);
    // Keep the same automatic cover on the shelf and in the reader. Only skip an
    // adjacent repeat in the opening chapter, preserving an explicit chapter pick.
    if (group !== item.reading_sections[0] || selected.choice || !selected.gallery.length) return selected;
    const header = cover(item)?.asset;
    if (!header || !selected.gallery.some(photo => photo.asset_ref === header)) return selected;
    return selection(item, slot, group.images?.filter(photo => photo.asset_ref !== header));
  };
  return { sources, permissions, accounts, suspended, permit, selection, select, cover, chapter, forget, failed, fail, retry };
}

export type ExperiencePhotos = ReturnType<typeof useExperiencePhotos>;
