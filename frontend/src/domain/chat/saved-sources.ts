import { z } from 'zod';
import { recordSourceSchema, type RecordSource } from './record-selection';

const statusSchema = recordSourceSchema.extend({
  connection_display_name: z.string(),
  display_name: z.string(),
  display_name_translated: z.string().nullish(),
  enabled: z.boolean(),
  available: z.boolean().nullish(),
  activation_required: z.boolean().optional(),
}).strip();

type Option = { source: RecordSource; name: string; account: string };

export function savedSourceOptions(response: unknown): Option[] {
  const { sources } = z.object({ sources: z.array(statusSchema) }).parse(response);
  const options = new Map<string, Option>();
  for (const item of sources) {
    if (!item.enabled || item.available === false || item.activation_required) continue;
    const { connection_id, source_name, connection_revision } = item;
    const identity = JSON.stringify([connection_id, source_name]);
    if (options.has(identity)) throw new Error('Ambiguous source connection');
    options.set(identity, {
      source: { connection_id, source_name, connection_revision },
      name: item.display_name_translated?.trim() || item.display_name.trim() || source_name,
      account: item.connection_display_name.trim() || connection_id,
    });
  }
  const labels = new Set<string>();
  const duplicates = new Set<string>();
  for (const { name, account } of options.values()) {
    const key = JSON.stringify([name, account]);
    if (labels.has(key)) duplicates.add(key);
    labels.add(key);
  }
  return Array.from(options.values(), option => duplicates.has(JSON.stringify([option.name, option.account]))
    ? { ...option, account: [option.account, option.source.connection_id, option.source.source_name].join(' · ') }
    : option);
}

/** Calendar days use the viewer's timezone, including days with an offset change. */
export function dayBoundary(day: string, exclusive = false): number | undefined {
  if (!day) return undefined;
  const date = new Date(day + 'T00:00:00');
  if (localDay(date.getTime() / 1000) !== day) return NaN;
  if (exclusive) date.setDate(date.getDate() + 1);
  return date.getTime() / 1000;
}

export function localDay(seconds?: number, exclusive = false): string {
  if (seconds === undefined) return '';
  const date = new Date((seconds - (exclusive ? 1 : 0)) * 1000);
  const two = (n: number) => String(n).padStart(2, '0');
  return [String(date.getFullYear()).padStart(4, '0'), two(date.getMonth() + 1), two(date.getDate())].join('-');
}
