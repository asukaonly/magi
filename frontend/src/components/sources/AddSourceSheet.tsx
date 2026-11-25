import { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  AlertCircle,
  ArrowUpRight,
  CheckCircle2,
  Download,
  PlugZap,
  RefreshCw,
  Search,
  SlidersHorizontal,
} from 'lucide-react';

import {
  pluginsApi,
  type SourceCatalogItem,
  type SourceCatalogResponse,
} from '@/api/modules/plugins';
import { PluginIcon } from '@/components/plugins/PluginIcon';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { LoadingSpinner } from '@/components/ui/loading-spinner';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';
import { useRequestOwner } from '@/hooks/useRequestOwner';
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

const DIRECT_CONNECT_STATUSES = new Set<SourceCatalogItem['status']>([
  'available',
  'connected',
]);

const MANUAL_SETUP_STATUSES = new Set<SourceCatalogItem['status']>([
  'setup_in_settings',
  'no_descriptor',
  'review_in_settings',
]);

function statusSortRank(item: SourceCatalogItem, isConnected: boolean): number {
  if (item.status === 'available' && !isConnected) return 0;
  if (isConnected || item.status === 'connected') return 1;
  if (MANUAL_SETUP_STATUSES.has(item.status)) return 2;
  return 3;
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
  const beginRead = useRequestOwner();
  const [catalog, setCatalog] = useState<SourceCatalogResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const openPanel = usePluginInstallPanelStore((state) => state.openPanel);

  const loadCatalog = useCallback(async () => {
    const isCurrent = beginRead('source-catalog');
    setLoading(true);
    setError(false);
    try {
      const response = await pluginsApi.getSourceCatalog();
      if (isCurrent()) {
        setCatalog(response);
      }
    } catch {
      if (isCurrent()) {
        setError(true);
      }
    } finally {
      if (isCurrent()) {
        setLoading(false);
      }
    }
  }, [beginRead]);

  useEffect(() => {
    if (!open) {
      return;
    }
    setSearchQuery('');
    void loadCatalog();
  }, [open, loadCatalog]);

  const connectedSet = useMemo(() => new Set(connectedPluginIds), [connectedPluginIds]);

  const sortedItems = useMemo(() => {
    const rawItems = catalog?.items ?? [];
    const normalizedSearch = searchQuery.trim().toLocaleLowerCase();
    const filtered = normalizedSearch
      ? rawItems.filter((item) => {
        const displayName = localizedPluginText(item.name, item.name_i18n, language);
        const displayDesc = localizedPluginText(item.description, item.description_i18n, language);
        return [item.plugin_id, item.name, displayName, displayDesc].some((value) =>
          value.toLocaleLowerCase().includes(normalizedSearch),
        );
      })
      : rawItems;

    return [...filtered].sort((left, right) => {
      const leftConnected = connectedSet.has(left.plugin_id) || left.status === 'connected';
      const rightConnected = connectedSet.has(right.plugin_id) || right.status === 'connected';
      const rankDiff = statusSortRank(left, leftConnected) - statusSortRank(right, rightConnected);
      if (rankDiff !== 0) {
        return rankDiff;
      }
      const leftName = localizedPluginText(left.name, left.name_i18n, language);
      const rightName = localizedPluginText(right.name, right.name_i18n, language);
      return leftName.localeCompare(rightName);
    });
  }, [catalog?.items, connectedSet, language, searchQuery]);

  const handleSelectDirectItem = (item: SourceCatalogItem) => {
    const displayName = localizedPluginText(item.name, item.name_i18n, language);
    onOpenChange(false);
    openPanel(item.plugin_id, {
      install: !item.installed,
      pluginName: displayName,
      pluginIcon: item.icon,
      context: 'source_marketplace',
      sourceScope: item.scope ?? undefined,
      onDone: (info) => {
        onConnected?.(info);
      },
    });
  };

  const handleOpenMarketplace = () => {
    onOpenChange(false);
    onOpenFullMarketplace?.();
  };

  const catalogMode = catalog?.catalog_mode ?? 'full';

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
          {(catalog?.items.length ?? 0) > 4 ? (
            <div className="relative mb-4">
              <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" aria-hidden="true" />
              <Input
                value={searchQuery}
                onChange={(event) => setSearchQuery(event.target.value)}
                aria-label={t('memory.sourcesPage.addSheet.searchPlaceholder')}
                placeholder={t('memory.sourcesPage.addSheet.searchPlaceholder')}
                className="h-9 pl-9 text-sm"
              />
            </div>
          ) : null}

          {loading ? (
            <div className="flex items-center justify-center gap-2 py-12 text-sm text-muted-foreground">
              <LoadingSpinner className="h-4 w-4" />
              <span>{t('memory.sourcesPage.addSheet.loading')}</span>
            </div>
          ) : error ? (
            <div role="alert" className="space-y-3 rounded-lg border border-destructive/30 bg-destructive/5 p-4">
              <p className="text-sm text-destructive">{t('memory.sourcesPage.addSheet.loadFailed')}</p>
              <Button type="button" variant="outline" size="sm" onClick={() => void loadCatalog()}>
                <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
                {t('common.retry')}
              </Button>
            </div>
          ) : sortedItems.length === 0 ? (
            <div className="rounded-lg bg-muted/40 px-4 py-8 text-center text-sm text-muted-foreground">
              {searchQuery.trim()
                ? t('memory.sourcesPage.addSheet.noMatches')
                : t('memory.sourcesPage.addSheet.empty')}
            </div>
          ) : (
            <div className="space-y-3">
              {catalogMode === 'installed_only' ? (
                <div className="flex items-center justify-between gap-2 rounded-md bg-muted/50 px-3 py-2 text-xs leading-5 text-muted-foreground">
                  <span>{t('memory.sourcesPage.addSheet.installedOnlyHint')}</span>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-7 shrink-0 px-2 text-xs"
                    onClick={() => void loadCatalog()}
                  >
                    {t('common.retry')}
                  </Button>
                </div>
              ) : null}

              {sortedItems.map((item) => {
                const displayName = localizedPluginText(item.name, item.name_i18n, language);
                const displayDesc = localizedPluginText(item.description, item.description_i18n, language);
                const isConnected = connectedSet.has(item.plugin_id) || item.status === 'connected';
                const canDirectConnect = isConnected || DIRECT_CONNECT_STATUSES.has(item.status);
                const needsManualSetup = !isConnected && MANUAL_SETUP_STATUSES.has(item.status);

                return (
                  <div
                    key={item.plugin_id}
                    data-testid={`add-source-item-${item.plugin_id}`}
                    data-source-status={item.status}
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
                          {!canDirectConnect ? (
                            <Badge variant="outline" className="gap-1 px-1.5 py-0 text-[11px] text-muted-foreground">
                              {!needsManualSetup ? <AlertCircle className="h-3 w-3" /> : null}
                              {t(`memory.sourcesPage.addSheet.statuses.${item.status}`)}
                            </Badge>
                          ) : null}
                        </div>
                        {displayDesc ? (
                          <p className="line-clamp-2 text-xs leading-5 text-muted-foreground">{displayDesc}</p>
                        ) : null}
                      </div>
                    </div>

                    {canDirectConnect ? (
                      <Button
                        type="button"
                        size="sm"
                        variant={isConnected ? 'outline' : 'secondary'}
                        className="h-8 shrink-0 px-3 text-xs"
                        onClick={() => handleSelectDirectItem(item)}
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
                    ) : needsManualSetup && onOpenFullMarketplace ? (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        className="h-8 shrink-0 px-3 text-xs"
                        onClick={handleOpenMarketplace}
                      >
                        <SlidersHorizontal className="mr-1 h-3.5 w-3.5" />
                        {t('memory.sourcesPage.addSheet.openInMarketplace')}
                      </Button>
                    ) : (
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        disabled
                        className="h-8 shrink-0 px-3 text-xs"
                      >
                        {t('memory.sourcesPage.addSheet.unavailableAction')}
                      </Button>
                    )}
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
              onClick={handleOpenMarketplace}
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
