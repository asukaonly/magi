import { useTranslation } from 'react-i18next';
import { DropdownMenuItem, DropdownMenuSeparator } from '@/components/ui/dropdown-menu';
import { PointMenu } from '@/components/ui/point-menu';
import { buildReplyPreviewFromMessage } from '@/domain/chat/presentation';
import type { ChatTimelineMessage, ChatTimelineReplyPreview } from '@/domain/chat/state';
import { replyFeedbackTarget } from '@/domain/chat/reply-feedback';
import type { MessageContextMenuState } from '@/hooks/useChatMessageOverlays';
import { KeepMessageItem } from './KeepMessageItem';

type ChatMessageContextMenuOverlayProps = {
  sessionId: string | null;
  messageContextMenu: MessageContextMenuState | null;
  onSetReplyTarget: (reply: ChatTimelineReplyPreview | null) => void;
  onStartReplyFeedback?: (target: ChatTimelineReplyPreview) => void;
  onCloseMessageContextMenu: () => void;
  onCopyMessage: (message: ChatTimelineMessage, mode: 'markdown' | 'plain') => void;
  onDeleteMessage: (message: ChatTimelineMessage) => void;
};

export const ChatMessageContextMenuOverlay = ({
  sessionId,
  messageContextMenu,
  onSetReplyTarget,
  onStartReplyFeedback,
  onCloseMessageContextMenu,
  onCopyMessage,
  onDeleteMessage,
}: ChatMessageContextMenuOverlayProps) => {
  const { t } = useTranslation();
  if (!messageContextMenu) return null;
  const { message, anchor } = messageContextMenu;
  const target = replyFeedbackTarget(message);

  return (
    <PointMenu
      key={message.id}
      anchor={anchor}
      label={t('chat.context.menu')}
      data-testid="chat-message-context-menu"
      onClose={onCloseMessageContextMenu}
    >
      <DropdownMenuItem onSelect={() => {
        const replyPreview = buildReplyPreviewFromMessage(message);
        if (replyPreview) onSetReplyTarget(replyPreview);
      }}>{t('chat.context.reply')}</DropdownMenuItem>
      {sessionId && message.messageId && message.role === 'user' && message.kind === 'user' && !message.streaming &&
        <KeepMessageItem key={JSON.stringify([sessionId, message.messageId])} sessionId={sessionId}
          messageId={message.messageId} close={onCloseMessageContextMenu} />}
      {target && onStartReplyFeedback ? (
        <DropdownMenuItem onSelect={() => onStartReplyFeedback(target)}>
          {t('chat.replyFeedback.action')}
        </DropdownMenuItem>
      ) : null}
      <DropdownMenuItem onSelect={() => onCopyMessage(message, 'markdown')}>
        {t('chat.context.copyMarkdown')}
      </DropdownMenuItem>
      <DropdownMenuItem onSelect={() => onCopyMessage(message, 'plain')}>
        {t('chat.context.copyPlain')}
      </DropdownMenuItem>
      <DropdownMenuSeparator />
      <DropdownMenuItem destructive onSelect={() => onDeleteMessage(message)}>
        {t('chat.context.delete')}
      </DropdownMenuItem>
    </PointMenu>
  );
};
