import { useTranslation } from 'react-i18next';
import { DropdownMenuItem, DropdownMenuSeparator } from '@/components/ui/dropdown-menu';
import { PointMenu } from '@/components/ui/point-menu';
import { buildReplyPreviewFromMessage } from '@/domain/chat/presentation';
import type { ChatTimelineMessage, ChatTimelineReplyPreview } from '@/domain/chat/state';
import type { MessageContextMenuState } from '@/hooks/useChatMessageOverlays';

type ChatMessageContextMenuOverlayProps = {
  messageContextMenu: MessageContextMenuState | null;
  onSetReplyTarget: (reply: ChatTimelineReplyPreview | null) => void;
  onCloseMessageContextMenu: () => void;
  onCopyMessage: (message: ChatTimelineMessage, mode: 'markdown' | 'plain') => void;
  onDeleteMessage: (message: ChatTimelineMessage) => void;
};

export const ChatMessageContextMenuOverlay = ({
  messageContextMenu,
  onSetReplyTarget,
  onCloseMessageContextMenu,
  onCopyMessage,
  onDeleteMessage,
}: ChatMessageContextMenuOverlayProps) => {
  const { t } = useTranslation();
  if (!messageContextMenu) return null;
  const { message, anchor } = messageContextMenu;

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
