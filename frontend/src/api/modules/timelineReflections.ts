import { z } from 'zod';
import { api, unwrapGatewayPayload } from '../client';

const entry = z.string().regex(/^me-[A-Za-z0-9][A-Za-z0-9-]*$/).max(131);
const id = z.string().min(1).max(512);
const timestamp = z.number().finite();
const linked = z.object({
  entry_id: entry,
  original_id: id,
  note_id: id,
  original_at: timestamp,
  note_at: timestamp,
  comment: z.string().nullable(),
}).strict();

const links = z.object({ items: z.array(linked).max(100), partial: z.boolean() }).strict();
const receipt = z.object({
  entry_id: entry,
  event_at: timestamp,
  memory_status: z.enum(['pending', 'ready']),
}).strict();

export type LinkedNotes = z.infer<typeof links>;
export type LinkedNote = z.infer<typeof linked>;

export async function readReflections(anchor: string, signal?: AbortSignal) {
  const result = await api.post('/timeline/reflections/read', { event_id: anchor }, { signal });
  const page = links.parse(unwrapGatewayPayload(result));
  const seen = new Set<string>();
  for (const row of page.items) {
    if (seen.has(row.entry_id) || row.original_id === row.note_id ||
      (row.original_id === anchor ? row.comment === null : row.note_id !== anchor || row.comment !== null)) {
      throw new Error('Unexpected reflection link');
    }
    seen.add(row.entry_id);
  }
  return page;
}

export async function writeReflection(anchor: string, entryId: string, text: string) {
  const result = await api.post('/timeline/reflections', { event_id: anchor, entry_id: entryId, text });
  const saved = receipt.parse(unwrapGatewayPayload(result));
  if (saved.entry_id !== entryId) throw new Error('Unexpected reflection receipt');
  return saved;
}

export async function detachReflection(link: LinkedNote) {
  const result = await api.post('/timeline/reflections/unlink', {
    event_id: link.original_id, entry_id: link.entry_id,
  });
  z.object({ ok: z.literal(true) }).strict().parse(unwrapGatewayPayload(result));
}
