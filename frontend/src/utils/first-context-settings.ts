import type { ActivationFlowSpec } from '@/api/modules/plugins';

/** Keep source grants visible even when onboarding suggests initial values.
 * Schedule controls remain first for FirstContextConnectionFields.
 */
export function firstContextSyncKeys(flow: ActivationFlowSpec) {
  const enabledKey = flow.enabled_key ?? '';
  if (!enabledKey.startsWith('sources.') || !enabledKey.endsWith('.enabled')) return [];
  const prefix = enabledKey.slice(0, -'.enabled'.length);
  const controls = [`${prefix}.sync_mode`, `${prefix}.sync_interval_minutes`];
  for (const field of flow.fields) {
    if (field.key.startsWith(`${prefix}.`) && field.key !== `${prefix}.max_items_per_sync`
      && !controls.includes(field.key)) controls.push(field.key);
  }
  return controls;
}
