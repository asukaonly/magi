import { type ImgHTMLAttributes, useCallback, useContext, useEffect } from 'react';
import { ProtectedImage } from '@/components/media/ProtectedImage';
import { resolveTimelineAssetUrl } from '@/utils/timelineAssetUrl';
import { TimelineMediaSuspended, trackTimelineImage, useTimelineMediaRevision } from './timelineMediaAccess';

export type ImagePresentation = Pick<ImgHTMLAttributes<HTMLImageElement>, 'onLoad' | 'style'> & { className: string };
export function TimelineImage({ asset, size, alt = '', fail, ...presentation }: ImagePresentation & {
  asset: string; size?: 256 | 640 | 1280; alt?: string; fail: (ref: string) => void;
}) {
  const ref = size ? `thumbnail://${size}/${asset}` : asset;
  const url = resolveTimelineAssetUrl(ref);
  const revision = useTimelineMediaRevision();
  const suspended = useContext(TimelineMediaSuspended);
  const source = asset.startsWith('source-object://');
  const blocked = source && (suspended || revision < 0);
  const unavailable = useCallback(() => fail(asset), [asset, fail]);
  useEffect(() => blocked ? undefined : trackTimelineImage(ref), [ref, blocked]);
  // WebKit draws a border around empty images. Preserve layout without a visible placeholder.
  if (blocked) return <img alt="" aria-hidden className={presentation.className}
    style={{ ...presentation.style, visibility: 'hidden' }}/>;
  return url ? <ProtectedImage key={(source ? revision : 0) + ref} src={url} alt={alt} {...presentation} eager={!size}
    onError={unavailable} onProtectedAccessError={unavailable}/> : null;
}
