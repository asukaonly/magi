import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { RefreshCw, RotateCcw, Save } from 'lucide-react';
import { toast } from 'sonner';

import type { SourceStatusItem } from '@/api/modules/sources';
import { ConnectionSettingsContext } from '@/components/settings/ConnectionSettingsContext';
import { SourceConnectionEditor } from '@/components/sources/SourceConnectionEditor';
import { Button } from '@/components/ui/button';
import {
  Sheet,
  SheetContent,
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
  return <ConnectionConfigSheet key={JSON.stringify([source.source_name, source.connection_id])}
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
  const [confirmingDiscard, setConfirmingDiscard] = useState(false);

  useEffect(() => {
    if (open) {
      setSaveError(null);
      setConfirmingDiscard(false);
    }
  }, [open]);

  const handleDiscard = () => {
    connectionSettings.discard();
    setSaveError(null);
    setConfirmingDiscard(false);
  };

  const handleReloadLatest = async () => {
    connectionSettings.discard();
    setSaveError(null);
    setConfirmingDiscard(false);
    await onRefreshSources();
  };

  const handleSave = async () => {
    setSaveError(null);
    setConfirmingDiscard(false);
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
    if (!nextOpen && connectionSettings.saving) return;
    if (!nextOpen && connectionSettings.dirty) {
      setConfirmingDiscard(previous => !previous);
      return;
    }
    if (!nextOpen) {
      connectionSettings.discard();
      setSaveError(null);
      setConfirmingDiscard(false);
    }
    onOpenChange(nextOpen);
  };

  const confirmDiscardAndClose = () => {
    connectionSettings.discard();
    setSaveError(null);
    setConfirmingDiscard(false);
    onOpenChange(false);
  };

  return (
    <Sheet open={open} onOpenChange={handleOpenChange}>
      <SheetContent
        side="right"
        className="flex w-full flex-col gap-0 p-0 sm:max-w-2xl"
        data-testid="memory-source-config-sheet"
      >
        <SheetHeader className="border-b border-border/60 px-6 py-5 text-left">
          <SheetTitle>
            {t('memory.sourcesPage.configSheet.title', { source: sourceLabel })}
          </SheetTitle>
          <SheetDescription>{t('memory.sourcesPage.configSheet.description')}</SheetDescription>
        </SheetHeader>

        <ConnectionSettingsContext.Provider value={connectionSettings}>
          <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5">
            <SourceConnectionEditor source={source} onRefreshSources={onRefreshSources} />
          </div>
        </ConnectionSettingsContext.Provider>

        <div className="space-y-3 border-t border-border/60 bg-background px-6 py-4">
          {confirmingDiscard ? (
            <div
              role="alert"
              data-testid="source-config-discard-confirm"
              className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-foreground"
            >
              <span>{t('memory.sourcesPage.configSheet.discardConfirmPrompt')}</span>
              <div className="flex items-center gap-2">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="h-7 px-2.5 text-xs"
                  onClick={() => setConfirmingDiscard(false)}
                >
                  {t('memory.sourcesPage.configSheet.keepEditing')}
                </Button>
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  className="h-7 px-2.5 text-xs"
                  onClick={confirmDiscardAndClose}
                >
                  {t('memory.sourcesPage.configSheet.discardAndClose')}
                </Button>
              </div>
            </div>
          ) : null}

          <div className="flex flex-wrap items-center justify-between gap-3">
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
            <div className="flex items-center gap-2">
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
                disabled={!connectionSettings.dirty || connectionSettings.saving}
              >
                <Save className="mr-1.5 h-3.5 w-3.5" />
                {connectionSettings.saving ? t('settings.saving') : t('settings.actions.save')}
              </Button>
            </div>
          </div>
        </div>
      </SheetContent>
    </Sheet>
  );
}
