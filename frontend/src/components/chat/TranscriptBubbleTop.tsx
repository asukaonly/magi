import { FileText, ImagePlus } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { ChatAttachment } from '@/api';
import {
  formatAttachmentKindLabel,
  formatAttachmentSize,
  resolveHistoryImagePreviewUrl,
} from '@/domain/chat/attachments';
import type { ChatTimelineReplyPreview } from '@/domain/chat/state';
import { ProtectedImage } from '@/components/media/ProtectedImage';

type TranscriptAttachmentsProps = {
  align: 'user' | 'assistant';
  attachments?: ChatAttachment[];
  currentSessionId?: string | null;
  onOpenImagePreview: (payload: { name: string; url: string }) => void;
};

export const TranscriptAttachments = ({
  align,
  attachments,
  currentSessionId,
  onOpenImagePreview,
}: TranscriptAttachmentsProps) => {
  const { t } = useTranslation();
  const visibleAttachments = Array.isArray(attachments) ? attachments : [];
  const imageAttachments = visibleAttachments.filter((attachment) => attachment.kind === 'image');
  const fileAttachments = visibleAttachments.filter((attachment) => attachment.kind !== 'image');

  if (visibleAttachments.length === 0) {
    return null;
  }

  const alignClass = align === 'user' ? 'justify-end' : 'justify-start';
  const imageButtonClass = align === 'user'
    ? 'group block h-20 w-20 overflow-hidden rounded-xl border border-border/55 bg-background text-left shadow-xs transition hover:border-border/80 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary/40 dark:focus-visible:ring-ring sm:h-24 sm:w-24'
    : 'group block w-fit max-w-[240px] overflow-hidden rounded-xl border border-border/45 bg-background text-left shadow-xs transition hover:border-border/75 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary/40 dark:focus-visible:ring-ring';
  const imageClass = align === 'user'
    ? 'block h-full w-full object-cover transition duration-200 group-hover:scale-[1.03]'
    : 'block max-h-[220px] min-h-20 w-auto max-w-full object-contain transition duration-200 group-hover:scale-[1.01]';

  return (
    <div className={`flex flex-col gap-1.5 ${align === 'user' ? 'items-end' : 'items-start'}`}>
      {imageAttachments.length > 0 ? (
        <div className={`flex flex-wrap gap-1.5 ${alignClass}`}>
          {imageAttachments.map((attachment) => {
            const previewUrl = resolveHistoryImagePreviewUrl(currentSessionId, attachment);

            return (
              <button
                key={attachment.attachment_id}
                type="button"
                onClick={() => {
                  if (!previewUrl) {
                    return;
                  }
                  onOpenImagePreview({
                    name: attachment.original_name,
                    url: previewUrl,
                  });
                }}
                aria-label={t('chat.attachments.openPreview')}
                className={imageButtonClass}
              >
                {previewUrl ? (
                  <ProtectedImage
                    src={previewUrl}
                    alt={attachment.original_name}
                    className={imageClass}
                  />
                ) : (
                  <div className={align === 'user'
                    ? 'flex h-full w-full items-center justify-center bg-muted/40 text-primary'
                    : 'flex h-24 w-24 items-center justify-center bg-muted/40 text-primary'}
                  >
                    <ImagePlus className="h-5 w-5" />
                  </div>
                )}
              </button>
            );
          })}
        </div>
      ) : null}
      {fileAttachments.length > 0 ? (
        <div className={`flex flex-wrap gap-1.5 ${alignClass}`}>
          {fileAttachments.map((attachment) => {
            const previewUrl = resolveHistoryImagePreviewUrl(currentSessionId, attachment);

            return (
              <div
                key={attachment.attachment_id}
                className="flex min-w-[180px] max-w-[240px] items-center gap-2.5 rounded-xl border border-border/55 bg-background px-3 py-2 text-left text-foreground"
              >
                {previewUrl ? (
                  <button
                    type="button"
                    onClick={() => onOpenImagePreview({
                      name: attachment.original_name,
                      url: previewUrl,
                    })}
                    aria-label={t('chat.attachments.openPreview')}
                    className="shrink-0 rounded-xl transition-opacity hover:opacity-90 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary/40 dark:focus-visible:ring-ring"
                  >
                    <ProtectedImage
                      src={previewUrl}
                      alt={attachment.original_name}
                      className="h-11 w-11 rounded-lg object-cover"
                    />
                  </button>
                ) : (
                  <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                    <FileText className="h-5 w-5" />
                  </div>
                )}
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm font-medium text-foreground">{attachment.original_name}</div>
                  <div className="truncate text-xs text-muted-foreground">
                    {formatAttachmentKindLabel(attachment, t)}
                    {typeof attachment.size_bytes === 'number' ? ` · ${formatAttachmentSize(attachment.size_bytes)}` : ''}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      ) : null}
    </div>
  );
};

type TranscriptBubbleTopProps = {
  align: 'user' | 'assistant';
  replyTo?: ChatTimelineReplyPreview | null;
  attachments?: ChatAttachment[];
  currentSessionId?: string | null;
  showReplyStrip: boolean;
  showAttachments: boolean;
  onOpenImagePreview: (payload: { name: string; url: string }) => void;
};

export const TranscriptBubbleTop = ({
  align,
  replyTo,
  attachments,
  currentSessionId,
  showReplyStrip,
  showAttachments,
  onOpenImagePreview,
}: TranscriptBubbleTopProps) => {
  const { t } = useTranslation();
  const hasReplyStrip = showReplyStrip && Boolean(replyTo);
  const visibleAttachments = showAttachments && Array.isArray(attachments) ? attachments : [];

  if (!hasReplyStrip && visibleAttachments.length === 0) {
    return null;
  }

  return (
    <>
      {hasReplyStrip && replyTo ? (
        <div className="mb-3 rounded-lg border border-border/45 bg-background/80 px-3 py-2 text-left text-foreground">
          <div className="text-[11px] font-medium uppercase tracking-[0.08em] text-muted-foreground">
            {replyTo.role === 'assistant' ? t('chat.reply.assistant') : t('chat.reply.user')}
          </div>
          <div className="mt-1 line-clamp-2 text-xs leading-5 text-foreground/85">
            {replyTo.contentExcerpt}
          </div>
        </div>
      ) : null}
      {visibleAttachments.length > 0 ? (
        <div className="mb-2.5">
          <TranscriptAttachments
            align={align}
            attachments={visibleAttachments}
            currentSessionId={currentSessionId}
            onOpenImagePreview={onOpenImagePreview}
          />
        </div>
      ) : null}
    </>
  );
};
