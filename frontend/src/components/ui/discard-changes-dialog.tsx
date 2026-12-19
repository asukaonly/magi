import { useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from './button';
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from './dialog';

export function DiscardChangesDialog({open, onKeep, onDiscard}: {
  open: boolean;
  onKeep: () => void;
  onDiscard: () => void;
}) {
  const { t } = useTranslation('app');
  const previous = useRef<HTMLElement | null>(null);
  return (
    <Dialog open={open} onOpenChange={next => { if (!next) onKeep(); }}>
      <DialogContent hideClose aria-describedby={undefined} className="w-[calc(100vw-2rem)] max-w-sm"
        onOpenAutoFocus={() => {
          previous.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
        }}
        onCloseAutoFocus={event => {
          event.preventDefault();
          if (previous.current?.closest('.magi-sheet[data-state="open"]')) previous.current.focus();
        }}>
        <DialogHeader className="pb-6"><DialogTitle>{t('controls.discardTitle')}</DialogTitle></DialogHeader>
        <DialogFooter className="flex-wrap">
          <Button type="button" variant="outline" onClick={onKeep}>{t('controls.keepEditing')}</Button>
          <Button type="button" variant="destructive" onClick={onDiscard}>{t('controls.discard')}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
