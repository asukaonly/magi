import { useRef } from 'react';

/** Restore the opener of a controlled dialog without taking focus from a newer modal. */
export function useDialogReturnFocus(onCloseAutoFocus?: (event: Event) => void) {
  const opener = useRef<HTMLElement | null>(null);
  return {
    onOpenAutoFocus() {
      opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    },
    onCloseAutoFocus(event: Event) {
      onCloseAutoFocus?.(event);
      if (event.defaultPrevented) return;
      event.preventDefault();
      const target = opener.current;
      if (!target?.isConnected || target === document.body || target.closest('[role="dialog"][data-state="closed"]')) return;
      const activeDialog = document.activeElement?.closest('[role="dialog"][data-state="open"]');
      if (!activeDialog || activeDialog.contains(target)) target.focus({ preventScroll: true });
    },
  };
}
