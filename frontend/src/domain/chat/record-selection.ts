import { z } from 'zod';

const identity = z.string().min(1).max(256).refine(value => value.trim() === value);
export const recordSourceSchema = z.object({
  connection_id: identity,
  source_name: identity,
  connection_revision: z.number().int().nonnegative().safe(),
}).strict();
export type RecordSource = z.infer<typeof recordSourceSchema>;

export const recordSourceKey = (source: RecordSource) =>
  JSON.stringify([source.connection_id, source.source_name, source.connection_revision]);

export const recordSelectionSchema = z.object({
  include_chat: z.boolean(),
  sources: z.array(recordSourceSchema),
  start: z.number().int().min(-62135596800).lt(253402300800).optional(),
  end: z.number().int().gt(-62135596800).max(253402300800).optional(),
}).strict().refine(({ include_chat, sources, start, end }) =>
  (include_chat || sources.length > 0)
  && (start === undefined || end === undefined || start < end)
  && new Set(sources.map(source => JSON.stringify([source.connection_id, source.source_name]))).size === sources.length);

export type RecordSelection = z.infer<typeof recordSelectionSchema>;

const scopePrefix = '["record_selection",';

export function scopedDraftSignature(selection: RecordSelection | null, draft: string): string {
  return selection ? JSON.stringify(['record_selection', recordSelectionSchema.parse(selection), draft]) : draft;
}

export function matchesRecordSelection(selection: RecordSelection | undefined, signature: string): boolean {
  if (!selection) return !signature.startsWith(scopePrefix);
  if (!signature.startsWith(scopePrefix)) return false;
  try {
    const parsed: unknown = JSON.parse(signature);
    return Array.isArray(parsed) && typeof parsed[2] === 'string'
      && scopedDraftSignature(selection, parsed[2]) === signature;
  } catch {
    return false;
  }
}
