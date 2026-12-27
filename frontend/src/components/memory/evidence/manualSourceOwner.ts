import { manualEntriesApi, type ManualEntry } from '@/api/modules/manualEntries';
import type { L1Event } from '@/api/modules/memory';

/** Only the owning, live manual entry can remove its projection. */
export async function manualSourceOwner(record: L1Event): Promise<ManualEntry | null> {
  if (record.source !== 'manual_entry' || !record.source_item_id) return null;
  const entry = await manualEntriesApi.get(record.source_item_id);
  return entry.entry_id === record.source_item_id && entry.l1_event_id === record.event_id && entry.deleted_at === null
    ? entry : null;
}
