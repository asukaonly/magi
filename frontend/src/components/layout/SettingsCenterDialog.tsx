import React, { useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { useDiscardGuard } from '@/components/ui/discard-changes-dialog';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { SettingsPage } from '@/components/settings/SettingsContent';
import { ErrorBoundary } from '@/components/ui/ErrorBoundary';
import type { SettingsPageHandle } from '@/types/settings';

interface SettingsCenterDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onNavigateToPath?: (path: string) => void;
}

const SettingsCenterDialog: React.FC<SettingsCenterDialogProps> = ({
  open,
  onOpenChange,
  onNavigateToPath,
}) => {
  const { t } = useTranslation('app');
  const pageRef = useRef<SettingsPageHandle>(null);
  const guard = useDiscardGuard({
    scope: open ? 'settings' : 'closed',
    dirty: () => Boolean(pageRef.current?.hasUnsavedChanges()),
    beforeDiscard: async () => { await pageRef.current?.discardChanges(); },
  });

  const requestClose = (path?: string) => {
    if (pageRef.current?.isSaving()) return;
    guard.request(() => {
      onOpenChange(false);
      if (path) onNavigateToPath?.(path);
    });
  };

  const handleOpenChange = (nextOpen: boolean) => {
    if (nextOpen) onOpenChange(true);
    else requestClose();
  };

  const shouldIgnoreOutsideInteraction = (target: EventTarget | null): boolean =>
    target instanceof HTMLElement && Boolean(target.closest('[data-select-field-menu]'));

  return (
    <>
      <Dialog open={open} modal={false} onOpenChange={handleOpenChange}>
        <DialogContent
          hideClose
          // Portaled dialogs may take focus without dismissing the settings workspace.
          onFocusOutside={(event) => event.preventDefault()}
          onInteractOutside={(event) => {
            if (shouldIgnoreOutsideInteraction(event.target)) {
              event.preventDefault();
            }
          }}
          onPointerDownOutside={(event) => {
            if (shouldIgnoreOutsideInteraction(event.target)) {
              event.preventDefault();
            }
          }}
          surface="settings-theme-surface" className="h-[86vh] max-w-5xl overflow-hidden rounded-2xl border border-[hsl(var(--app-chrome-divider)/0.75)] p-0 shadow-[0_24px_64px_-12px_hsl(var(--shadow-color)/0.16)] dark:shadow-[0_24px_64px_-12px_hsl(var(--shadow-color)/0.6)]"
        >
          <DialogHeader className="sr-only">
            <DialogTitle>{t('settings.title')}</DialogTitle>
            <DialogDescription>{t('settings.subtitle')}</DialogDescription>
          </DialogHeader>
          <div data-testid="settings-center-shell" className="h-full overflow-hidden rounded-[inherit]">
            <ErrorBoundary
              resetKey={open}
              fallback={
                <div className="flex h-full flex-col items-center justify-center gap-4 p-8 text-center">
                  <div>
                    <h2 className="text-base font-semibold text-foreground">{t('settings.errorTitle')}</h2>
                    <p className="mt-2 max-w-md text-sm text-muted-foreground">{t('settings.errorDescription')}</p>
                  </div>
                  <div className="flex items-center gap-2">
                    <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
                      {t('settings.actions.close')}
                    </Button>
                    <Button type="button" onClick={() => window.location.reload()}>
                      {t('settings.refresh')}
                    </Button>
                  </div>
                </div>
              }
            >
              <SettingsPage
                ref={pageRef}
                onRequestClose={() => requestClose()}
                onNavigateToPath={onNavigateToPath ? requestClose : undefined}
              />
            </ErrorBoundary>
          </div>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={guard.dialog.open}
        busy={guard.dialog.busy}
        title={t('settings.closeConfirm.title')}
        description={t('settings.closeConfirm.description')}
        cancelLabel={t('settings.closeConfirm.cancel')}
        confirmLabel={t('settings.closeConfirm.confirm')}
        destructive
        onCancel={guard.dialog.onKeep}
        onConfirm={guard.dialog.onDiscard}
      />
    </>
  );
};

export default SettingsCenterDialog;
