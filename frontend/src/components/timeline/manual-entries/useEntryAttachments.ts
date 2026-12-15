import { useCallback, useEffect, useRef, useState } from 'react';

import { manualEntriesApi } from '@/api/modules/manualEntries';
import { APP_EVENTS, subscribeToAppEvent } from '@/constants/events';
import { resolveTimelineAssetUrl } from '@/utils/timelineAssetUrl';

export const MAX_UPLOAD_MB = 10;

type AttachmentDraft = {
  draftId: string;
  previewUrl: string;
  fileName: string | null;
} & (
  | { status: 'ready'; assetRef: string; file: File | null }
  | { status: 'uploading' }
  | { status: 'error'; retryFile: File | null; unavailable?: boolean }
);

export function useEntryAttachments(open: boolean) {
  const [attachments, setAttachments] = useState<AttachmentDraft[]>([]);
  const controllers = useRef(new Map<string, AbortController>());
  const previews = useRef(new Map<string, string>());

  const releaseDraftFiles = useCallback(() => {
    for (const controller of controllers.current.values()) controller.abort();
    controllers.current.clear();
    for (const url of previews.current.values()) URL.revokeObjectURL(url);
    previews.current.clear();
  }, []);

  const resetAttachments = useCallback((savedRefs: readonly string[] = []) => {
    releaseDraftFiles();
    setAttachments(savedRefs.map((ref) => ({
      draftId: crypto.randomUUID(), fileName: null, previewUrl: resolveTimelineAssetUrl(ref) ?? '',
      assetRef: ref, status: 'ready', file: null,
    })));
  }, [releaseDraftFiles]);

  useEffect(() => releaseDraftFiles, [releaseDraftFiles]);
  useEffect(() => {
    if (!open) resetAttachments();
  }, [open, resetAttachments]);
  useEffect(() => subscribeToAppEvent(APP_EVENTS.MEMORY_CLEAR_STARTED, () => {
    releaseDraftFiles();
    setAttachments((current) => current.filter((draft) => draft.fileName === null));
  }), [releaseDraftFiles]);

  const upload = useCallback(async (draftId: string, file: File | null) => {
    if (!file || controllers.current.has(draftId)) return;
    const controller = new AbortController();
    controllers.current.set(draftId, controller);
    setAttachments((current) => current.map((draft) =>
      draft.draftId === draftId ? { ...draft, status: 'uploading' } : draft));
    try {
      const { asset_ref } = await manualEntriesApi.uploadAsset(file, { signal: controller.signal });
      if (!controller.signal.aborted) {
        setAttachments((current) => current.map((draft) =>
          draft.draftId === draftId
            ? { draftId, previewUrl: draft.previewUrl, fileName: file.name, status: 'ready', assetRef: asset_ref, file }
            : draft));
      }
    } catch {
      if (!controller.signal.aborted) {
        setAttachments((current) => current.map((draft) =>
          draft.draftId === draftId ? { ...draft, status: 'error', retryFile: file } : draft));
      }
    } finally {
      controllers.current.delete(draftId);
    }
  }, []);

  const uploadFile = useCallback(async (file: File) => {
    const draftId = crypto.randomUUID();
    if (file.size > MAX_UPLOAD_MB * 1024 * 1024) {
      setAttachments((current) => [...current, {
        draftId, previewUrl: '', fileName: file.name, status: 'error', retryFile: null,
      }]);
      return;
    }
    const previewUrl = URL.createObjectURL(file);
    previews.current.set(draftId, previewUrl);
    setAttachments((current) => [...current, { draftId, previewUrl, fileName: file.name, status: 'uploading' }]);
    await upload(draftId, file);
  }, [upload]);

  const markUnavailable = useCallback((error: unknown): boolean => {
    if (!error || typeof error !== 'object' || !('code' in error) ||
      error.code !== 'attachment_unavailable' || !('details' in error)) return false;
    const details = error.details;
    if (!details || typeof details !== 'object' || !('indices' in details) || !Array.isArray(details.indices)) {
      return false;
    }
    const indices: unknown[] = details.indices;
    // Match the submitted drafts, even if another file was added during the save.
    const expired = new Set(attachments
      .filter((_, index) => indices.includes(index))
      .map((draft) => draft.draftId));
    if (!expired.size) return false;
    setAttachments((current) => current.map((draft) =>
      expired.has(draft.draftId) && draft.status === 'ready'
        ? { ...draft, status: 'error', retryFile: draft.file, unavailable: true }
        : draft));
    return true;
  }, [attachments]);

  const removeAttachment = useCallback((draftId: string) => {
    controllers.current.get(draftId)?.abort();
    controllers.current.delete(draftId);
    const preview = previews.current.get(draftId);
    if (preview) URL.revokeObjectURL(preview);
    previews.current.delete(draftId);
    setAttachments((current) => current.filter((draft) => draft.draftId !== draftId));
  }, []);

  return { attachments, uploadFile, retryUpload: upload, removeAttachment, resetAttachments, markUnavailable };
}
