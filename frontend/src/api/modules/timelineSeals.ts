import { z } from 'zod';
import { api, unwrapGatewayPayload } from '../client';

const handle = z.string().regex(/^[a-f0-9]{32}$/);
const key = z.object({ seal_id: handle }).strict();
const row = key.extend({ timestamp: z.number().finite(), source: z.string().min(1) });
const opened = row.extend({
  content: z.string(), correction_status: z.enum(['uncorrected', 'later_corrected', 'unknown']),
});
const shelf = z.object({ items: z.array(row).max(50), next_cursor: handle.nullable() }).strict();

export type SealedItem = z.infer<typeof row>;
export type OpenedItem = z.infer<typeof opened>;
export type SealedPage = z.infer<typeof shelf>;

export async function sealOriginal(eventId: string) {
  const result = await api.post('/timeline/seals', {event_id: eventId});
  return key.parse(unwrapGatewayPayload(result));
}

export const maxSealSelection = 50;
const selectionReceipt = z.object({
  selected: z.number().int().min(2).max(maxSealSelection),
  sealed: z.number().int().min(1).max(maxSealSelection),
}).strict();

export async function sealSelection(ids: string[]) {
  if (ids.length < 2 || ids.length > maxSealSelection || new Set(ids).size !== ids.length ||
    ids.some(id => !id.trim())) {
    throw new Error('Invalid original selection');
  }
  const result = await api.post('/timeline/seals', {event_ids: ids});
  const receipt = selectionReceipt.parse(unwrapGatewayPayload(result));
  if (receipt.selected !== ids.length || receipt.sealed > ids.length) {
    throw new Error('Unexpected seal receipt');
  }
  return receipt.sealed;
}

export async function sealedPage(before: string | null, signal: AbortSignal) {
  const result = await api.post('/timeline/seals/list', {before}, {signal});
  const page = shelf.parse(unwrapGatewayPayload(result));
  const ids = new Set(page.items.map(item => item.seal_id));
  if (ids.size !== page.items.length || (before && ids.has(before)) ||
    (page.next_cursor && page.items.at(-1)?.seal_id !== page.next_cursor)) {
    throw new Error('Invalid sealed record page');
  }
  return page;
}

export async function openSealed(item: SealedItem, signal: AbortSignal) {
  const result = await api.post('/timeline/seals/open', {seal_id: item.seal_id}, {signal});
  const current = opened.parse(unwrapGatewayPayload(result));
  if (current.seal_id !== item.seal_id || current.source !== item.source || current.timestamp !== item.timestamp) {
    throw new Error('Sealed record changed');
  }
  return current;
}

export async function releaseSealed(item: SealedItem) {
  const result = await api.post('/timeline/seals/release', {seal_id: item.seal_id});
  z.object({ok: z.literal(true)}).strict().parse(unwrapGatewayPayload(result));
}
