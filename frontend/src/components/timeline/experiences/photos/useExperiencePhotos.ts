import { useCallback, useMemo, useState, useSyncExternalStore } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { z } from 'zod';
import type { Experience, ExperienceImage } from '@/api/modules/timelineExperiences';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { centerLocalStorage, centerStorageKey } from '@/runtime/center-storage';
import { getRuntimeConfig } from '@/runtime/config';

// These are presentation choices for this device. A saved key is never used as an image URL.
const settings = z.object({
  sources: z.array(z.object({ source: z.string(), connection: z.string(), allowed: z.boolean() })),
  picks: z.array(z.object({
    experience: z.string(), slot: z.string(), key: z.string(),
    upload: z.string().nullable(),
  })),
});
type Preferences = z.infer<typeof settings>;
type PhotoSource = Preferences['sources'][number];
export type PhotoSlot = 'cover' | 'unassigned' | `chapter:${string}`;
export const slotFor = (id: string | null): PhotoSlot => id === null ? 'unassigned' : `chapter:${id}`;
export const photoKey = (photo: ExperienceImage) => JSON.stringify([photo.event_id, photo.asset_ref]);
export const sourceKey = (source: string, connection: string) => JSON.stringify([source, connection]);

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

export function useExperiencePhotos() {
  const { t } = useTranslation('app');
  const key = 'timeline.experiencePhotos.' + encodeURIComponent(getRuntimeConfig().profileId ?? '');
  const scope = centerStorageKey(key);
  const snapshot = useSyncExternalStore(subscribe, () => read(key));
  const [failed, setFailed] = useState(() => new Set<string>());
  const retry = useCallback(() => setFailed(new Set()), []);
  useTimelineInvalidation(retry);
  const fail = useCallback((ref: string) =>
    setFailed(previous => previous.has(ref) ? previous : new Set(previous).add(ref)), []);
  const { sources, picks } = useMemo(() => decode(snapshot), [snapshot]);
  const permissions = new Map(sources.map(s => [sourceKey(s.source, s.connection), s.allowed]));
  const save = (update: (current: Preferences) => Preferences) => {
    if (scope !== centerStorageKey(key)) return;
    try {
      centerLocalStorage().setItem(key, JSON.stringify(update(decode(read(key)))));
    } catch {
      // If a preference cannot be replaced, retire any previously stored consent.
      try { centerLocalStorage().removeItem(key); } catch { /* Storage is unavailable. */ }
      toast.error(t('timeline.readExperience.photos.saveFailed'));
    }
    listeners.forEach(notify => notify());
  };
  const permit = ({ source, connection, allowed }: PhotoSource) => {
    save(current => ({
      ...current, sources: [...current.sources.filter(s => s.connection !== connection || s.source !== source),
        { source, connection, allowed }],
    }));
    retry();
  };
  const available = (images: ExperienceImage[] = []) => images.filter(photo =>
    !photo.connection_id || permissions.get(sourceKey(photo.source, photo.connection_id)));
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
  return { sources, permissions, permit, selection, select, forget, failed, fail, retry };
}

export type ExperiencePhotos = ReturnType<typeof useExperiencePhotos>;
