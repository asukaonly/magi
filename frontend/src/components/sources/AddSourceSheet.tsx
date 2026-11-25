import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowUpRight, CheckCircle2, Download, PlugZap, RefreshCw } from 'lucide-react';

import type { InstallableItem } from '@/api/modules/systemSuggestions';
import { PluginIcon } from '@/components/plugins/PluginIcon';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { LoadingSpinner } from '@/components/ui/loading-spinner';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';
import { useInstallableSources } from '@/hooks/useInstallableSources';
import {
  usePluginInstallPanelStore,
  type PluginInstallDoneInfo,
} from '@/stores/pluginInstallPanel';
import { localizedPluginText } from '@/utils/plugin-display-groups';

interface AddSourceSheetProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  connectedPluginIds?: string[];
  onConnected?: (info?: PluginInstallDoneInfo) => void;
  onOpenFullMarketplace?: () => void;
}

export function AddSourceSheet({
  open,
  onOpenChange,
  connectedPluginIds = [],
  onConnected,
  onOpenFullMarketplace,
}: AddSourceSheetProps) {
  const { t, i18n } = useTranslation('app');
  const language = i18n.resolvedLanguage ?? i18n.language;
  const { items, catalogMode, loading, error, refresh } = useInstallableSources(open);
  const openPanel = usePluginInstallPanelStore((state) => state.openPanel);

  const connectedSet = useMemo(() => new Set(connectedPluginIds), [connectedPluginIds]);

  const sortedItems = useMemo(() => {
    return [...items].sort((left, right) => {
      const leftConnected = connectedSet.has(left.plugin_id) ? 1 : 0;
      const rightConnected = connectedSet.has(right.plugin_id) ? 1 : 0;
      if (leftConnected !== rightConnected) {
        return leftConnected - rightConnected;
      }
      if (left.installed !== right.installed) {
        return left.installed ? -1 : 1;
      }
      const leftName = localizedPluginText(left.name, left.name_i18n, language);
      const rightName = localizedPluginText(right.name, right.name_i18n, language);
      return leftName.localeCompare(rightName);
    });
  }, [connectedSet, items, language]);

  const handleSelectItem = (item: InstallableItem) => {
    const displayName = localizedPluginText(item.name, item.name_i18n, language);
    onOpenChange(false);
    openPanel(item.plugin_id, {
      install: !item.installed,
      pluginName: displayName,
      pluginIcon: item.icon,
      context: 'source_marketplace',
      onDone: (info) => {
        onConnected?.(info);
      },
    });
  };

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="right"
        className="flex w-full flex-col gap-0 p-0 sm:max-w-lg"
        data-testid="memory-sources-add-sheet"
      >
        <SheetHeader className="border-b border-border/60 px-6 py-5 text-left">
          <SheetTitle>{t('memory.sourcesPage.addSheet.title')}</SheetTitle>
          <SheetDescription>{t('memory.sourcesPage.addSheet.description')}</SheetDescription>
        </SheetHeader>

        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5">
          {loading ? (
            <div className="flex items-center justify-center gap-2 py-12 text-sm text-muted-foreground">
              <LoadingSpinner className="h-4 w-4" />
              <span>{t('memory.sourcesPage.addSheet.loading')}</span>
            </div>
          ) : error ? (
            <div role="alert" className="space-y-3 rounded-lg border border-destructive/30 bg-destructive/5 p-4">
              <p className="text-sm text-destructive">{t('memory.sourcesPage.addSheet.loadFailed')}</p>
              <Button type="button" variant="outline" size="sm" onClick={() => void refresh()}>
                <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
                {t('common.retry')}
              </Button>
            </div>
          ) : sortedItems.length === 0 ? (
            <div className="rounded-lg bg-muted/40 px-4 py-8 text-center text-sm text-muted-foreground">
              {t('memory.sourcesPage.addSheet.empty')}
            </div>
          ) : (
            <div className="space-y-3">
              {catalogMode === 'installed_only' ? (
                <p className="rounded-md bg-muted/50 px-3 py-2 text-xs leading-5 text-muted-foreground">
                  {t('memory.sourcesPage.addSheet.installedOnlyHint')}
                </p>
              ) : null}
              {sortedItems.map((item) => {
                const displayName = localizedPluginText(item.name, item.name_i18n, language);
                const displayDesc = localizedPluginText(item.description, item.description_i18n, language);
                const isConnected = connectedSet.has(item.plugin_id);
                return (
                  <div
                    key={item.plugin_id}
                    data-testid={`add-source-item-${item.plugin_id}`}
                    className="flex items-start justify-between gap-3 rounded-lg border border-border/60 bg-background/80 p-3.5 transition-colors hover:border-border"
                  >
                    <div className="flex min-w-0 flex-1 items-start gap-3">
                      <div className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-md bg-muted/60">
                        <PluginIcon iconId={item.icon} className="h-5 w-5" />
                      </div>
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="truncate text-sm font-medium text-foreground">{displayName}</span>
                          {isConnected ? (
                            <Badge variant="secondary" className="gap-1 px-1.5 py-0 text-[11px]">
                              <CheckCircle2 className="h-3 w-3" />
                              {t('memory.sourcesPage.addSheet.connectedBadge')}
                            </Badge>
                          ) : item.installed ? (
                            <Badge variant="outline" className="px-1.5 py-0 text-[11px]">
                              {t('memory.sourcesPage.addSheet.installedBadge')}
                            </Badge>
                          ) : null}
                        </div>
                        {displayDesc ? (
                          <p className="line-clamp-2 text-xs leading-5 text-muted-foreground">{displayDesc}</p>
                        ) : null}
                      </div>
                    </div>
                    <Button
                      type="button"
                      size="sm"
                      variant={isConnected ? 'outline' : 'secondary'}
                      className="h-8 shrink-0 px-3 text-xs"
                      onClick={() => handleSelectItem(item)}
                    >
                      {item.installed ? (
                        <>
                          <PlugZap className="mr-1 h-3.5 w-3.5" />
                          {isConnected
                            ? t('memory.sourcesPage.addSheet.addAnother')
                            : t('memory.sourcesPage.addSheet.connect')}
                        </>
                      ) : (
                        <>
                          <Download className="mr-1 h-3.5 w-3.5" />
                          {t('memory.sourcesPage.addSheet.installAndConnect')}
                        </>
                      )}
                    </Button>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {onOpenFullMarketplace ? (
          <div className="flex items-center justify-between border-t border-border/60 bg-muted/20 px-6 py-3.5">
            <span className="text-xs text-muted-foreground">
              {t('memory.sourcesPage.addSheet.marketplaceHint')}
            </span>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-8 px-2.5 text-xs"
              onClick={() => {
                onOpenChange(false);
                onOpenFullMarketplace();
              }}
            >
              <span>{t('memory.sourcesPage.addSheet.browseAllPlugins')}</span>
              <ArrowUpRight className="ml-1 h-3.5 w-3.5" />
            </Button>
          </div>
        ) : null}
      </SheetContent>
    </Sheet>
  );
}
