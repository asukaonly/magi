import { type ImgHTMLAttributes, useCallback, useEffect, useSyncExternalStore } from 'react';
import { invalidatePrivateResourceUrl } from '@/api/modules/privateResources';
import { ProtectedImage } from '@/components/media/ProtectedImage';
import { resolveTimelineAssetUrl } from '@/utils/timelineAssetUrl';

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

export type ImagePresentation = Pick<ImgHTMLAttributes<HTMLImageElement>, 'onLoad' | 'style'> & { className: string };
export function TimelineImage({ asset, size, alt = '', fail, ...presentation }: ImagePresentation & {
  asset: string; size?: 256 | 640 | 1280; alt?: string; fail: (ref: string) => void;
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
