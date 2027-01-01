import React, { useMemo } from 'react';
import { RefreshCw, ShieldX, TriangleAlert } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import {
  type PluginContribution,
  type PluginPackageState,
} from '@/api/modules/plugins';
import { PluginIcon } from '@/components/plugins/PluginIcon';
import { PluginConnectionsPanel } from '@/components/plugins/PluginConnectionsPanel';
import { PluginPackageTrust } from '@/components/plugins/PluginPackageTrust';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import {
  buildInstalledPluginDisplayItems,
  getInstalledItemDescription,
  getInstalledItemMemberNames,
  getInstalledItemName,
  type InstalledPluginDisplayItem,
} from '@/utils/plugin-display-groups';

type TFunction = (key: string, options?: Record<string, unknown>) => string;

const statusPillBase = 'inline-flex items-center gap-1 rounded-sm px-1.5 py-0.5 text-[11px] font-medium';

const collectContributionEntries = (
  item: InstalledPluginDisplayItem,
): Array<{ plugin: PluginPackageState; contribution: PluginContribution }> =>
  item.plugins.flatMap((plugin) =>
    plugin.contributions.map((contribution) => ({ plugin, contribution }))
  );

/**
 * Helper function to get plugin-specific translation with fallback.
 */
const getPluginTranslation = (
  t: TFunction,
  pluginId: string,
  key: string,
  fallback: string
): string => {
  const translationKey = `settings.plugins.${pluginId}.${key}`;
  const translated = t(translationKey);
  return translated === translationKey ? fallback : translated;
};

interface PluginsSectionProps {
  plugins: PluginPackageState[];
  loading?: boolean;
  dirty?: boolean;
  onRescan: () => Promise<void>;
  onPluginAction: (pluginId: string, action: 'reload') => Promise<void>;
  processingIds: Record<string, string>;
}

export const PluginsSection: React.FC<PluginsSectionProps> = ({
  plugins,
  loading = false,
  dirty = false,
  onRescan,
  onPluginAction,
  processingIds,
}) => {
  const { t, i18n } = useTranslation('app');
  const language = i18n?.language ?? 'zh-CN';
  const displayItems = useMemo(() => buildInstalledPluginDisplayItems(plugins), [plugins]);
  const pluginCount = displayItems.length;

  const handleItemAction = async (
    item: InstalledPluginDisplayItem,
    action: 'reload',
  ) => {
    for (const plugin of item.plugins) {
      await onPluginAction(plugin.manifest.plugin_id, action);
    }
  };

  return (
    <div className="space-y-5 pt-1">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <span className="text-xs text-muted-foreground tabular-nums">
          {pluginCount === 1
            ? t('settings.pluginPackages.summaryOne', { count: pluginCount })
            : t('settings.pluginPackages.summary', { count: pluginCount })}
        </span>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => void onRescan()}
          disabled={dirty}
        >
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          {t('settings.pluginPackages.actions.rescan')}
        </Button>
      </div>

      {loading ? (
        <div className="border-t border-[hsl(var(--settings-subnav-border)/0.6)] pt-6">
          <div className="py-8 text-center text-sm text-muted-foreground">
            {t('settings.pluginPackages.loading')}
          </div>
        </div>
      ) : (
        <div className="space-y-4">
          {displayItems.map((item) => {
            const itemEnabled = item.plugins.some((plugin) => plugin.enabled);
            const itemHealthy = item.plugins.every((plugin) => plugin.healthy);
            const itemTrusted = item.plugins.every((plugin) => plugin.trusted);
            const operation = item.plugins
              .map((plugin) => processingIds[plugin.manifest.plugin_id])
              .find(Boolean);
            const contributionEntries = collectContributionEntries(item);
            const lastErrorPlugin = item.plugins.find((plugin) => plugin.last_error);
            const memberNames = getInstalledItemMemberNames(item, language);
            const itemName = item.group
              ? getInstalledItemName(item, language)
              : getPluginTranslation(t, item.primary.manifest.plugin_id, 'name', item.primary.manifest.name);
            const itemDescription = item.group
              ? getInstalledItemDescription(item, language)
              : getPluginTranslation(
                  t,
                  item.primary.manifest.plugin_id,
                  'description',
                  item.primary.manifest.description || t('settings.pluginPackages.emptyDescription')
                );
            const metadataItems = item.group
              ? [
                  t('settings.pluginPackages.group.entryCount', { count: item.plugins.length }),
                  ...memberNames,
                ]
              : [
                  `v${item.primary.manifest.version}`,
                  item.primary.manifest.source,
                  ...memberNames,
                ];
            const externalPlugins = item.plugins.filter((plugin) => plugin.manifest.source !== 'builtin');

            return (
              <section
                key={item.id}
                className="space-y-4 rounded-xl border border-[hsl(var(--settings-subnav-border)/0.6)] bg-[hsl(var(--settings-card))] p-5"
                data-testid={`installed-plugin-${item.id}`}
              >
                <div className="space-y-4">
                  <div className="flex flex-wrap items-start justify-between gap-4">
                    <div className="flex min-w-0 flex-1 gap-3">
                      <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[hsl(var(--settings-shell)/0.72)] text-foreground">
                        <PluginIcon
                          iconId={item.group?.icon || item.primary.manifest.icon}
                          className="h-6 w-6"
                        />
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="text-[15px] font-semibold leading-6 text-foreground">
                            {itemName}
                          </h3>
                          <span className={cn(statusPillBase, itemEnabled ? 'status-success' : 'bg-muted text-muted-foreground')}>
                            {itemEnabled ? t('settings.pluginPackages.status.enabled') : t('settings.pluginPackages.status.disabled')}
                          </span>
                          {!itemHealthy ? (
                            <span className={cn(statusPillBase, 'status-error')}>
                              {t('settings.pluginPackages.status.unhealthy')}
                            </span>
                          ) : null}
                          {!itemTrusted ? (
                            <span className={cn(statusPillBase, 'status-warning')}>
                              <ShieldX className="h-3 w-3" aria-hidden="true" />
                              {t('settings.pluginPackages.status.untrusted')}
                            </span>
                          ) : null}
                        </div>
                        <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted-foreground">
                          {metadataItems.map((meta, index) => (
                            <React.Fragment key={`${meta}-${index}`}>
                              {index > 0 ? <span aria-hidden="true" className="opacity-50">·</span> : null}
                              <span>{meta}</span>
                            </React.Fragment>
                          ))}
                        </div>
                        <p className="mt-2 max-w-3xl text-sm leading-6 text-muted-foreground">
                          {itemDescription}
                        </p>
                      </div>
                    </div>

                    <div className="flex shrink-0 flex-wrap gap-2">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={dirty || operation === 'reload'}
                        onClick={() => void handleItemAction(item, 'reload')}
                      >
                        <RefreshCw className={operation === 'reload' ? 'h-3.5 w-3.5 animate-spin' : 'h-3.5 w-3.5'} aria-hidden="true" />
                        {t('settings.pluginPackages.actions.reload')}
                      </Button>
                    </div>
                  </div>

                  {contributionEntries.length > 0 ? (
                    <div className="grid gap-x-6 gap-y-3 border-t border-[hsl(var(--settings-subnav-border)/0.45)] pt-3.5 sm:grid-cols-2">
                      {contributionEntries.map(({ plugin, contribution }) => (
                        <div
                          key={`${plugin.manifest.plugin_id}:${contribution.contribution_id}`}
                          className="min-w-0 space-y-0.5"
                        >
                          <div className="flex items-baseline gap-2">
                            <p className="min-w-0 truncate text-sm font-medium text-foreground">
                              {getPluginTranslation(
                                t,
                                plugin.manifest.plugin_id,
                                `contributions.${contribution.contribution_id}.display_name`,
                                contribution.display_name
                              )}
                            </p>
                            <span className="shrink-0 text-xs text-muted-foreground">
                              {t(`settings.marketplace.contributionType.${contribution.contribution_type}`, {
                                defaultValue: contribution.contribution_type,
                              })}
                            </span>
                          </div>
                          <p className="line-clamp-2 text-xs leading-5 text-muted-foreground">
                            {getPluginTranslation(
                              t,
                              plugin.manifest.plugin_id,
                              `contributions.${contribution.contribution_id}.description`,
                              contribution.description || contribution.contribution_id
                            )}
                          </p>
                        </div>
                      ))}
                    </div>
                  ) : null}

                  {lastErrorPlugin?.last_error ? (
                    <div role="alert" className="status-error rounded-lg px-3.5 py-3 text-sm">
                      <div className="flex items-center gap-2 font-medium">
                        <TriangleAlert className="h-4 w-4 shrink-0" aria-hidden="true" />
                        {t('settings.pluginPackages.status.lastError')}
                      </div>
                      <p className="mt-1.5 text-xs leading-5">{lastErrorPlugin.last_error}</p>
                    </div>
                  ) : null}

                  {externalPlugins.length > 0 ? (
                    <div className="space-y-4 border-t border-[hsl(var(--settings-subnav-border)/0.45)] pt-4">
                      {externalPlugins.map((plugin) => (
                        <div key={plugin.manifest.plugin_id} className="space-y-3">
                          <PluginPackageTrust plugin={plugin} onAuthorized={onRescan} />
                          <PluginConnectionsPanel
                            pluginId={plugin.manifest.plugin_id}
                            pluginName={plugin.manifest.name}
                            fields={plugin.manifest.settings_fields}
                            actions={plugin.manifest.settings_actions}
                            blocks={plugin.manifest.settings_ui_blocks}
                            canEnable={plugin.trusted}
                            renderConnection={plugin.manifest.contribution_types.includes('storage') ? (connection) => (
                              <div className="space-y-2 text-sm">
                                <p>{t('plugins.connections.storageConnectionId')}: <code className="select-all break-all">{connection.connection_id}</code></p>
                                <p className="text-muted-foreground">{t('plugins.connections.storageSelectionHint')}</p>
                              </div>
                            ) : undefined}
                          />
                        </div>
                      ))}
                    </div>
                  ) : null}

                </div>
              </section>
            );
          })}
        </div>
      )}
    </div>
  );
};

export default PluginsSection;
