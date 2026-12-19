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

export function pointMenuTriggerProps(onOpen?: (anchor: PointMenuAnchor) => void): HTMLAttributes<HTMLElement> {
  if (!onOpen) return {};
  return {
    tabIndex: 0,
    role: 'group',
    'aria-haspopup': 'menu',
    'aria-keyshortcuts': 'Shift+F10',
    onContextMenu(event) {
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
