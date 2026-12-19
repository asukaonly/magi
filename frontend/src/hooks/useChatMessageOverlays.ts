import { useCallback, useEffect, useState } from 'react';
import type { PointMenuAnchor } from '@/components/ui/point-menu';
import type { ChatTimelineMessage } from '@/domain/chat/state';

export type MessageContextMenuState = {
  message: ChatTimelineMessage;
  anchor: PointMenuAnchor;
};

export function useChatMessageOverlays(currentSessionId: string | null) {
  const [messageContextMenu, setMessageContextMenu] = useState<MessageContextMenuState | null>(null);
  const closeMessageContextMenu = useCallback(() => setMessageContextMenu(null), []);
  const openMessageContextMenu = useCallback((message: ChatTimelineMessage, anchor: PointMenuAnchor) => {
    setMessageContextMenu({ message, anchor });
  }, []);

  useEffect(() => {
    closeMessageContextMenu();
  }, [closeMessageContextMenu, currentSessionId]);

  return { messageContextMenu, closeMessageContextMenu, openMessageContextMenu };
}
