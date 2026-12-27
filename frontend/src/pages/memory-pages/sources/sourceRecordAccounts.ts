import type { L1Event } from '@/api/modules/memory';
import type { SourceStatusItem } from '@/api/modules/sources';
import { sourceAccountLabel } from '@/lib/sourceIdentity';
import type { OverviewTranslateFn } from '../overview/overviewModel';

/** Keep disconnected history identifiable. Its ID may filter records, but cannot grant media access. */
export function sourceRecordAccounts(
  connections: SourceStatusItem[], records: L1Event[], selected: string | null, t: OverviewTranslateFn,
) {
  const labels = new Map(connections.map(item => [item.connection_id, sourceAccountLabel(item, connections)]));
  const disconnected = (id: string) => t('memory.sourcesPage.detail.disconnectedAccount', { id });
  const name = (id: string) => labels.get(id) ?? disconnected(id);
  const recordName = (item: L1Event) => {
    const id = item.metadata_json?.source_connection_id;
    return typeof id === 'string' && id ? name(id) : undefined;
  };
  const ids = new Set(labels.keys());
  if (selected) ids.add(selected);
  for (const item of records) {
    const id = item.metadata_json?.source_connection_id;
    if (typeof id === 'string' && id) ids.add(id);
  }
  const options = Array.from(ids, value => ({ value, label: name(value) }));
  return { name, recordName, options };
}
export type SourceRecordAccounts = ReturnType<typeof sourceRecordAccounts>;
