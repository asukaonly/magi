import { X } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { ProtectedImage } from '@/components/media/ProtectedImage';
import { LoadingSpinner } from '@/components/ui/loading-spinner';
import { cn } from '@/lib/utils';
import { asEventHandler } from '@/utils/as-event-handler';
import { MAX_UPLOAD_MB, type useEntryAttachments } from './useEntryAttachments';

type PreviewProps = Pick<ReturnType<typeof useEntryAttachments>, 'attachments' | 'retryUpload' | 'removeAttachment'>;

export function EntryAttachmentPreviews({ attachments, retryUpload, removeAttachment }: PreviewProps) {
  const { t } = useTranslation('app');
  return (
    <>
      {attachments.map((a) => a.status === 'error' ? (
        <div key={a.draftId} role="group" aria-label={a.fileName || t('timeline.manualEntry.attachmentAlt')}
          className="flex max-w-full items-center gap-2 rounded-md border border-destructive/40 p-2">
          {a.previewUrl && <ProtectedImage src={a.previewUrl} alt="" className="h-12 w-12 rounded object-cover" />}
          <div className="min-w-0">
            <p className="break-all text-xs">{a.fileName || t('timeline.manualEntry.attachmentAlt')}</p>
            <p role="alert" className="text-xs text-destructive">{a.unavailable
              ? t(a.retryFile ? 'timeline.manualEntry.errors.retryImage' : 'timeline.manualEntry.errors.replaceImage')
              : a.retryFile
                ? t('timeline.manualEntry.errors.uploadFailed')
                : t('timeline.manualEntry.errors.imageTooLarge', { maxMb: MAX_UPLOAD_MB })}</p>
            <div className="mt-1 flex gap-3 text-xs">
              {a.retryFile && <button type="button" className="underline"
                onClick={asEventHandler(() => retryUpload(a.draftId, a.retryFile))}>
                {t('timeline.manualEntry.retryUpload')}
              </button>}
              <button type="button" className="underline" onClick={() => removeAttachment(a.draftId)}>
                {t('timeline.manualEntry.removeImage')}
              </button>
            </div>
          </div>
        </div>
      ) : (
        <div
          key={a.draftId}
          className={cn(
            'group relative h-16 w-16 overflow-hidden rounded-md bg-[hsl(var(--app-chrome-surface)/0.68)] shadow-[inset_0_0_0_1px_hsl(var(--border)/0.36)]',
            a.status === 'uploading' && 'opacity-60',
          )}
        >
          {a.previewUrl ? (
            <ProtectedImage
              src={a.previewUrl}
              alt={t('timeline.manualEntry.attachmentAlt', { defaultValue: '附件图片' })}
              className="h-full w-full object-cover"
            />
          ) : null}
          {a.status === 'uploading' && (
            <div className="absolute inset-0 flex items-center justify-center">
              <LoadingSpinner className="h-4 w-4 text-white drop-shadow-sm" />
            </div>
          )}
          <button
            type="button"
            onClick={() => removeAttachment(a.draftId)}
            title={t('timeline.manualEntry.removeImage', { defaultValue: '移除' })}
            className="absolute right-1 top-1 rounded-full bg-foreground/70 p-0.5 text-background opacity-0 transition-opacity group-hover:opacity-100 focus-visible:opacity-100"
          >
            <X className="h-3 w-3" />
          </button>
        </div>
      ))}
    </>
  );
}
