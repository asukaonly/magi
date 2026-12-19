import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { RefreshCw, RotateCcw, Save } from 'lucide-react';
import { toast } from 'sonner';

import type { SourceStatusItem } from '@/api/modules/sources';
import { ConnectionSettingsContext } from '@/components/settings/ConnectionSettingsContext';
import { SourceConnectionEditor } from '@/components/sources/SourceConnectionEditor';
import { Button } from '@/components/ui/button';
import { useDiscardGuard } from '@/components/ui/discard-changes-dialog';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import {
  Sheet,
  SheetBody,
  SheetContent,
  SheetFooter,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';
import { useConnectionSettings } from '@/hooks/useConnectionSettings';
import { getErrorMessage } from '@/utils/error-handler';

interface SourceConfigSheetProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  sourceLabel: string;
  selectedSourceName: string;
  selectedConnectionId?: string | null;
  statuses: SourceStatusItem[];
  onRefreshSources: () => Promise<void>;
}

export function SourceConfigSheet(props: SourceConfigSheetProps) {
  const { t } = useTranslation('app');
  const { selectedSourceName, selectedConnectionId, statuses } = props;
  const matches = useMemo(() => statuses.filter(source =>
    source.source_name === selectedSourceName && (!selectedConnectionId || source.connection_id === selectedConnectionId)
  ), [selectedSourceName, selectedConnectionId, statuses]);
  if (matches.length !== 1) {
    return (
      <Sheet open={props.open} onOpenChange={props.onOpenChange}>
        <SheetContent>
          <SheetHeader>
            <SheetTitle>{t('memory.sourcesPage.configSheet.title', { source: props.sourceLabel })}</SheetTitle>
            <SheetDescription>{t(selectedConnectionId
              ? 'memory.sourcesPage.configSheet.connectionUnavailable'
              : 'memory.sourcesPage.chooseConnection')}</SheetDescription>
          </SheetHeader>
        </SheetContent>
      </Sheet>
    );
  }
  const source = matches[0];
  return <ConnectionConfigSheet key={JSON.stringify([source.plugin_id, source.source_name, source.connection_id])}
    {...props} source={source} />;
}

function ConnectionConfigSheet({
  open,
  onOpenChange,
  sourceLabel,
  source,
  onRefreshSources,
}: Pick<SourceConfigSheetProps, 'open' | 'onOpenChange' | 'sourceLabel' | 'onRefreshSources'> & { source: SourceStatusItem }) {
  const { t } = useTranslation('app');
  const connectionSettings = useConnectionSettings();
  const [saveError, setSaveError] = useState<string | null>(null);
  const guard = useDiscardGuard({
    scope: open ? 'editing' : 'closed',
    dirty: connectionSettings.dirty,
    busy: connectionSettings.saving,
  });

  useEffect(() => {
    if (open) setSaveError(null);
  }, [open]);

  const handleDiscard = () => {
    connectionSettings.discard();
    setSaveError(null);
  };

  const handleReloadLatest = async () => {
    handleDiscard();
    await onRefreshSources();
  };

  const handleSave = async () => {
    setSaveError(null);
    const snapshot = connectionSettings.capture();
    const validationError = connectionSettings.validate(snapshot);
    if (validationError) {
      setSaveError(validationError);
      return;
    }
    try {
      await connectionSettings.save(snapshot);
      await onRefreshSources();
      toast.success(t('memory.sourcesPage.configSheet.saved'));
    } catch (error: unknown) {
      const message = getErrorMessage(error) || t('memory.sourcesPage.configSheet.saveFailed');
      setSaveError(message);
      toast.error(message);
    }
  };

  const handleOpenChange = (nextOpen: boolean) => {
    if (nextOpen) onOpenChange(true);
    else guard.request(() => {
      handleDiscard();
      onOpenChange(false);
    });
  };

  return (
    <Sheet open={open} onOpenChange={handleOpenChange}>
      <SheetContent size="lg" data-testid="memory-source-config-sheet">
        <SheetHeader>
          <SheetTitle>
            {t('memory.sourcesPage.configSheet.title', { source: sourceLabel })}
          </SheetTitle>
          <SheetDescription>{t('memory.sourcesPage.configSheet.description')}</SheetDescription>
        </SheetHeader>

        <ConnectionSettingsContext.Provider value={connectionSettings}>
          <SheetBody>
            <SourceConnectionEditor source={source} onRefreshSources={onRefreshSources} />
          </SheetBody>
        </ConnectionSettingsContext.Provider>

        <SheetFooter className="flex-wrap justify-between gap-3">
          <p
            role={saveError ? 'alert' : undefined}
            className={
              saveError || connectionSettings.hasConflict
                ? 'text-xs font-medium text-destructive'
                : connectionSettings.dirty
                  ? 'text-xs font-medium text-primary'
                  : 'text-xs text-muted-foreground'
            }
          >
            {saveError
              || (connectionSettings.hasConflict
                ? t('plugins.connections.conflict')
                : connectionSettings.dirty
                  ? t('settings.pendingChanges')
                  : t('settings.allChangesSaved'))}
          </p>
          <div className="ml-auto flex flex-wrap items-center justify-end gap-2">
            {connectionSettings.hasConflict ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void handleReloadLatest()}
                disabled={connectionSettings.saving}
              >
                <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
                {t('memory.sourcesPage.configSheet.reloadLatest')}
              </Button>
            ) : null}
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleDiscard}
              disabled={!connectionSettings.dirty || connectionSettings.saving}
            >
              <RotateCcw className="mr-1.5 h-3.5 w-3.5" />
              {t('settings.actions.discard')}
            </Button>
            <Button
              type="button"
              size="sm"
              onClick={() => void handleSave()}
              disabled={!connectionSettings.dirty}
              busy={connectionSettings.saving}
            >
              {!connectionSettings.saving && <Save className="h-3.5 w-3.5" />}
              {connectionSettings.saving ? t('settings.saving') : t('settings.actions.save')}
            </Button>
          </div>
        </SheetFooter>
        <ConfirmDialog
          data-testid="source-config-discard-confirm"
          open={guard.dialog.open}
          busy={guard.dialog.busy}
          destructive
          title={t('memory.sourcesPage.configSheet.discardConfirmPrompt')}
          cancelLabel={t('memory.sourcesPage.configSheet.keepEditing')}
          confirmLabel={t('memory.sourcesPage.configSheet.discardAndClose')}
          onCancel={guard.dialog.onKeep}
          onConfirm={guard.dialog.onDiscard}
        />
      </SheetContent>
    </Sheet>
  );
}
