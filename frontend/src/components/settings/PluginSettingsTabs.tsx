import React from 'react';

import type { PluginSettingsLayoutSpec, PluginSettingsLayoutTabSpec } from '@/api/modules/plugins';
import { useTranslation } from 'react-i18next';
import { Tabs, TabsList, TabsTrigger, TabsPanels } from '@/components/ui/tabs';

interface PluginSettingsTabsProps {
  layout: PluginSettingsLayoutSpec | null;
  children: React.ReactNode;
  values: Record<string, unknown>;
  onChange: (key: string, value: unknown) => void;
}

const tabLabel = (tab: PluginSettingsLayoutTabSpec): string =>
  tab.label_translated || tab.label || tab.value;

const tabDescription = (tab: PluginSettingsLayoutTabSpec): string | null =>
  tab.description_translated || tab.description || null;

const tabUnavailableReason = (tab: PluginSettingsLayoutTabSpec): string | null =>
  tab.unavailable_reason_translated || tab.unavailable_reason || null;

export const isTabsSettingsLayout = (layout: unknown): layout is PluginSettingsLayoutSpec => {
  if (!layout || typeof layout !== 'object') {
    return false;
  }
  const candidate = layout as Partial<PluginSettingsLayoutSpec>;
  return candidate.kind === 'tabs' && typeof candidate.controller_key === 'string' && Array.isArray(candidate.tabs);
};

export const getActiveSettingsTab = (
  layout: PluginSettingsLayoutSpec | null,
  values: Record<string, unknown>
): PluginSettingsLayoutTabSpec | null => {
  if (!layout?.tabs.length) {
    return null;
  }
  const selectedValue = String(values[layout.controller_key] ?? '');
  return layout.tabs.find((tab) => String(tab.value) === selectedValue) ?? layout.tabs[0] ?? null;
};

export const PluginSettingsTabs: React.FC<PluginSettingsTabsProps> = ({
  layout,
  values,
  onChange,
  children,
}) => {
  const { t } = useTranslation('app');
  const activeTab = getActiveSettingsTab(layout, values);
  if (!layout || !activeTab) return <div className="space-y-5">{children}</div>;
  const unavailableReason = activeTab.available === false ? tabUnavailableReason(activeTab) : null;
  const activeDescription = tabDescription(activeTab);

  return (
    <Tabs
      value={activeTab.value}
      activationMode="manual"
      onValueChange={value => onChange(layout.controller_key, value)}
    >
      <TabsList aria-label={t('settings.marketplace.contributionType.source')} className="h-auto flex-wrap gap-1">
        {layout.tabs.map(tab => (
          <TabsTrigger
            key={tab.tab_id || tab.value}
            value={tab.value}
            disabled={tab.available === false}
            className="whitespace-normal break-words"
          >
            {tabLabel(tab)}
          </TabsTrigger>
        ))}
      </TabsList>
      <TabsPanels values={layout.tabs.map(tab => tab.value)} activeValue={activeTab.value} className="mt-3 space-y-5">
        {unavailableReason ? (
          <p className="rounded-lg border border-border bg-muted/50 px-4 py-3 text-sm">{unavailableReason}</p>
        ) : activeDescription ? (
          <p className="max-w-3xl text-xs leading-6 text-muted-foreground">{activeDescription}</p>
        ) : null}
        {children}
      </TabsPanels>
    </Tabs>
  );
};

export default PluginSettingsTabs;
