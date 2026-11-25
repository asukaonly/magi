import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { RotateCcw, Save } from 'lucide-react';
import { toast } from 'sonner';

import { pluginsApi, type PluginPackageState } from '@/api/modules/plugins';
import type { SourceStatusItem } from '@/api/modules/sources';
import { ConnectionSettingsContext } from '@/components/settings/ConnectionSettingsContext';
import TimelineSourcesSection from '@/components/settings/TimelineSourcesSection';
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
  statuses: SourceStatusItem[];
  onRefreshSources: () => Promise<void>;
  onBrowseMarketplace?: () => void;
}

export function SourceConfigSheet({
  open,
  onOpenChange,
  sourceLabel,
  selectedSourceName,
  statuses,
  onRefreshSources,
  onBrowseMarketplace,
}: SourceConfigSheetProps) {
  const { t } = useTranslation('app');
  const connectionSettings = useConnectionSettings();
  const [plugins, setPlugins] = useState<PluginPackageState[]>([]);
  const [pluginsLoading, setPluginsLoading] = useState(false);
  const [activeSelection, setActiveSelection] = useState<string | null>(selectedSourceName);
  const [saveError, setSaveError] = useState<string | null>(null);

  useEffect(() => {
    setActiveSelection(selectedSourceName);
  }, [selectedSourceName, open]);

  const loadPlugins = useCallback(async () => {
    setPluginsLoading(true);
    try {
      const response = await pluginsApi.list();
      setPlugins(response.plugins || []);
    } catch {
      // Keep current plugins snapshot if refresh fails while sheet is open.
    } finally {
      setPluginsLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open) {
      return;
    }
    setSaveError(null);
    void loadPlugins();
  }, [open, loadPlugins]);

  const handleRefreshAll = useCallback(async () => {
    await Promise.all([loadPlugins(), onRefreshSources()]);
  }, [loadPlugins, onRefreshSources]);

  const handleDiscard = () => {
    connectionSettings.discard();
    setSaveError(null);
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
      await handleRefreshAll();
      toast.success(t('memory.sourcesPage.configSheet.saved'));
    } catch (error: unknown) {
      const message = getErrorMessage(error) || t('memory.sourcesPage.configSheet.saveFailed');
      setSaveError(message);
      toast.error(message);
    }
  };

  const handleOpenChange = (nextOpen: boolean) => {
    if (!nextOpen) {
      connectionSettings.discard();
      setSaveError(null);
    }
    onOpenChange(nextOpen);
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
            <TimelineSourcesSection
              installedPlugins={plugins}
              statuses={statuses}
              loadingStatus={pluginsLoading && statuses.length === 0}
              selectedSourceName={activeSelection}
              onSelectSource={setActiveSelection}
              onRefreshSources={handleRefreshAll}
              onPluginInstalled={handleRefreshAll}
              onBrowseMarketplace={onBrowseMarketplace}
            />
          </div>
        </ConnectionSettingsContext.Provider>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border/60 bg-background px-6 py-4">
          <p
            role={saveError ? 'alert' : undefined}
            className={
              saveError
                ? 'text-xs font-medium text-destructive'
                : connectionSettings.dirty
                  ? 'text-xs font-medium text-primary'
                  : 'text-xs text-muted-foreground'
            }
          >
            {saveError
              || (connectionSettings.dirty
                ? t('settings.pendingChanges')
                : t('settings.allChangesSaved'))}
          </p>
          <div className="flex items-center gap-2">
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
      </SheetContent>
    </Sheet>
  );
}
