import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from './button';
import { useDialogReturnFocus } from './useDialogReturnFocus';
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
  const returnFocus = useDialogReturnFocus(onCloseAutoFocus);
  return (
    <Dialog open={open} onOpenChange={next => { if (!next && !busy) onCancel(); }}>
      <DialogContent
        hideClose dismissLocked={busy} aria-busy={busy} data-testid={testId}
        {...(description == null ? { 'aria-describedby': undefined } : {})}
        className="flex max-h-[90dvh] w-[calc(100vw-2rem)] max-w-md flex-col"
        {...returnFocus}
      >
        <DialogHeader className="min-h-0 overflow-y-auto pb-6 wrap-anywhere">
          <DialogTitle className="text-base leading-6">{title}</DialogTitle>
          {description != null && <DialogDescription className="leading-6">{description}</DialogDescription>}
        </DialogHeader>
        <DialogFooter className="shrink-0 flex-wrap" onKeyDown={event => {
          // The actions can already have focus while Radix is registering the layer.
          // Once registered, its document capture handler consumes Escape first.
          if (open && !busy && event.key === 'Escape' && !event.defaultPrevented && !event.nativeEvent.isComposing) {
            event.preventDefault();
            onCancel();
          }
        }}>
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
