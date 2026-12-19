import { useRef, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from './button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from './dialog';

interface ConfirmDialogProps {
  open: boolean;
  title: string;
  description?: ReactNode;
  confirmLabel: string;
  cancelLabel?: string;
  busy?: boolean;
  destructive?: boolean;
  onCancel: () => void;
  onConfirm: () => void;
  onCloseAutoFocus?: (event: Event) => void;
  'data-testid'?: string;
}

/** The caller owns completion and failure. Only a successful action should close the dialog. */
export function ConfirmDialog({
  open, title, description, confirmLabel, cancelLabel, busy = false, destructive = false,
  onCancel, onConfirm, onCloseAutoFocus, 'data-testid': testId,
}: ConfirmDialogProps) {
  const { t } = useTranslation('app');
  const previous = useRef<HTMLElement | null>(null);
  return (
    <Dialog open={open} onOpenChange={next => { if (!next && !busy) onCancel(); }}>
      <DialogContent
        hideClose dismissLocked={busy} aria-busy={busy} data-testid={testId}
        {...(description == null ? { 'aria-describedby': undefined } : {})}
        className="flex max-h-[90dvh] w-[calc(100vw-2rem)] max-w-md flex-col"
        onOpenAutoFocus={() => {
          previous.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
        }}
        onCloseAutoFocus={event => {
          onCloseAutoFocus?.(event);
          if (event.defaultPrevented) return;
          event.preventDefault();
          const target = previous.current;
          if (!target?.isConnected || target === document.body || target.closest('[role="dialog"][data-state="closed"]')) return;
          const activeDialog = document.activeElement?.closest('[role="dialog"][data-state="open"]');
          if (!activeDialog || activeDialog.contains(target)) target.focus({ preventScroll: true });
        }}
      >
        <DialogHeader className="min-h-0 overflow-y-auto pb-6 wrap-anywhere">
          <DialogTitle className="text-base leading-6">{title}</DialogTitle>
          {description != null && <DialogDescription className="leading-6">{description}</DialogDescription>}
        </DialogHeader>
        <DialogFooter className="shrink-0 flex-wrap">
          <Button type="button" variant="outline" disabled={busy} onClick={onCancel}>
            {cancelLabel ?? t('common.cancel')}
          </Button>
          <Button type="button" variant={destructive ? 'destructive' : 'default'} busy={busy} onClick={onConfirm}>
            {confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
