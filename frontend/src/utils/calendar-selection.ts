import type { PluginSettingsUiBlockSpec } from '@/api/modules/plugins';

export const calendarPicker = (blocks?: PluginSettingsUiBlockSpec[]) =>
  blocks?.find(block => block.presentation === 'calendar_list');

export const hasCalendarSelection = (value: unknown): value is string[] =>
  Array.isArray(value) && value.length > 0
  && value.every((id: unknown) => typeof id === 'string' && id.trim().length > 0);

export const calendarEnabledKey = (block?: PluginSettingsUiBlockSpec): string | undefined => {
  const prefix = block?.value_key.match(/^sources\.[^.]+\./)?.[0];
  return prefix ? prefix + 'enabled' : undefined;
};

/** The calendar picker and its source switch must change in the same draft. */
export function calendarSelectionUpdates(
  block: PluginSettingsUiBlockSpec | undefined, key: string, value: unknown,
): Record<string, unknown> {
  const updates: Record<string, unknown> = { [key]: value };
  if (key === block?.value_key && !hasCalendarSelection(value)) {
    const enabledKey = calendarEnabledKey(block);
    if (enabledKey) updates[enabledKey] = false;
  }
  return updates;
}
