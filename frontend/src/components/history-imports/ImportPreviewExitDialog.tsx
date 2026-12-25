import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog';
import { useDialogReturnFocus } from '@/components/ui/useDialogReturnFocus';

interface ImportPreviewExitDialogProps {
  open: boolean;
  busy: boolean;
  onCancel: () => void;
  onKeep: () => void;
  onDiscard: () => void;
}

export function ImportPreviewExitDialog({
  open, busy, onCancel, onKeep, onDiscard,
}: ImportPreviewExitDialogProps) {
  const { t } = useTranslation('onboarding');
  const returnFocus = useDialogReturnFocus();
  return (
    <Dialog open={open} onOpenChange={next => { if (!next && !busy) onCancel(); }}>
      <DialogContent className="max-w-md" dismissLocked={busy} aria-busy={busy} {...returnFocus}>
        <DialogHeader className="pb-5">
          <DialogTitle>{t('firstContext.history.leave.title')}</DialogTitle>
          <DialogDescription className="leading-6">{t('firstContext.history.leave.body')}</DialogDescription>
        </DialogHeader>
        <DialogFooter className="flex-wrap">
          <Button variant="outline" disabled={busy} onClick={onKeep}>
            {t('firstContext.history.leave.keep')}
          </Button>
          <Button variant="destructive" busy={busy} onClick={onDiscard}>
            {t('firstContext.history.leave.discard')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
