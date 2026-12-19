import { useEffect, useRef, type HTMLAttributes, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from './dropdown-menu';

export type PointMenuAnchor = {
  trigger: HTMLElement;
  x: number;
  y: number;
  keyboard: boolean;
};

const EDGE = 8;

/** Keep the browser's copy action when a pointer lands on selected text. */
function hitsSelection(trigger: HTMLElement, x: number, y: number) {
  const selection = trigger.ownerDocument.getSelection();
  if (!selection || selection.isCollapsed) return false;
  for (let i = 0; i < selection.rangeCount; i++) {
    const range = selection.getRangeAt(i);
    if (!range.intersectsNode(trigger)) continue;
    // Check individual lines so a click in the gap beside a short line still opens the menu.
    for (const rect of range.getClientRects()) {
      if (x >= rect.left && x < rect.right && y >= rect.top && y < rect.bottom) return true;
    }
  }
  return false;
}

export function usePointMenuTrigger(onOpen?: (anchor: PointMenuAnchor) => void): HTMLAttributes<HTMLElement> {
  const pressedSelection = useRef<boolean | null>(null);
  if (!onOpen) return {};
  return {
    tabIndex: 0,
    role: 'group',
    'aria-haspopup': 'menu',
    'aria-keyshortcuts': 'Shift+F10',
    onMouseDown(event) {
      // WebKit can select a word between mousedown and contextmenu on a plain right click.
      pressedSelection.current = event.button === 2 || event.ctrlKey
        ? hitsSelection(event.currentTarget, event.clientX, event.clientY)
        : null;
    },
    onContextMenu(event) {
      const selected = pressedSelection.current ?? hitsSelection(event.currentTarget, event.clientX, event.clientY);
      pressedSelection.current = null;
      if (selected || event.defaultPrevented) return;
      event.preventDefault();
      event.stopPropagation();
      onOpen({ trigger: event.currentTarget, x: event.clientX, y: event.clientY, keyboard: false });
    },
    onKeyDown(event) {
      if (event.target !== event.currentTarget) return;
      if (event.key !== 'ContextMenu' && !(event.shiftKey && event.key === 'F10')) return;
      event.preventDefault();
      event.stopPropagation();
      const bounds = event.currentTarget.getBoundingClientRect();
      onOpen({ trigger: event.currentTarget, x: bounds.left + EDGE, y: bounds.top + EDGE, keyboard: true });
    },
  };
}

interface PointMenuProps {
  anchor: PointMenuAnchor;
  label: string;
  onClose: () => void;
  children: ReactNode;
}

export function PointMenu({ anchor, label, onClose, children, ...props }: PointMenuProps) {
  const content = useRef<HTMLDivElement>(null);
  const { trigger, x, y } = anchor;
  const focusInitialItem = useRef(anchor.keyboard);

  useEffect(() => {
    const dismissOnScroll = (event: Event) => {
      if (event.target instanceof Node && content.current?.contains(event.target)) return;
      onClose();
    };
    window.addEventListener('scroll', dismissOnScroll, true);
    return () => window.removeEventListener('scroll', dismissOnScroll, true);
  }, [onClose]);

  // A viewport anchor lets the shared dropdown handle overflow, flipping and
  // keyboard navigation even inside a transformed or scrolling container.
  return (
    <DropdownMenu open modal={false} onOpenChange={(open) => { if (!open) onClose(); }}>
      {createPortal(
        <DropdownMenuTrigger
          disabled
          aria-hidden="true"
          className="pointer-events-none invisible fixed size-px"
          style={{
            left: Math.max(EDGE, Math.min(x, window.innerWidth - EDGE)),
            top: Math.max(EDGE, Math.min(y, window.innerHeight - EDGE)),
          }}
        />,
        document.body,
      )}
      <DropdownMenuContent
        {...props}
        ref={content}
        aria-labelledby={undefined}
        aria-label={label}
        align="start"
        sticky="always"
        collisionPadding={EDGE}
        sideOffset={0}
        className="max-h-(--radix-dropdown-menu-content-available-height) min-w-[min(180px,100vw-16px)] max-w-[calc(100vw-16px)] overflow-y-auto overscroll-contain"
        onFocus={(event) => {
          // The keyboard event that opened a point menu predates the dropdown.
          if (!focusInitialItem.current || event.target !== event.currentTarget) return;
          focusInitialItem.current = false;
          event.currentTarget.querySelector<HTMLElement>('[role="menuitem"]:not([data-disabled])')?.focus({ preventScroll: true });
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          if (trigger.isConnected && document.activeElement === document.body) {
            trigger.focus({ preventScroll: true });
          }
        }}
      >
        {children}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
