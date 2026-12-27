import { z } from 'zod';

import type { L1Event } from '../memory';

export interface SourceRecordsQuery {
  source: string;
  source_connection_id?: string;
  start_date?: string;
  end_date?: string;
  query?: string;
  limit?: number;
  cursor?: string;
}

export interface SourceRecordsPage {
  items: L1Event[];
  next_cursor: string | null;
  partial: boolean;
}

const identity = z.string().min(1);
const label = identity.max(512);
const count = z.number().int().positive().max(2 ** 31 - 1);
const imageSchema = z.strictObject({
  source: identity,
  connection_id: identity,
  event_id: z.string().regex(/^[A-Za-z0-9_-]{1,128}$/),
  asset_ref: z.string().regex(/^source-object:\/\/[A-Za-z0-9_-]{1,128}\.[a-f0-9]{64}$/),
});
const presentationSchema = z.strictObject({
  kind: z.enum(['photo', 'music', 'browser']),
  title: label.optional(),
  artist: label.optional(),
  album: label.optional(),
  location: label.optional(),
  photo_count: count.optional(),
  visit_count: count.optional(),
  domain: label.optional(),
  open_url: identity.max(4096).optional(),
  image: imageSchema.optional(),
});

export type SourcePresentation = z.infer<typeof presentationSchema>;

const recordSchema = z.strictObject({
  event_id: identity,
  timestamp: z.number(),
  event_type: identity,
  source: identity,
  content: z.string(),
  memory_domain: identity,
  retention_class: identity,
  importance_score: z.number(),
  cognition_eligible: z.boolean(),
  correction_status: z.enum(['uncorrected', 'later_corrected', 'unknown']),
  metadata_json: z.strictObject({ source_connection_id: identity.optional() }),
  presentation: z.unknown(),
});

const pageSchema = z.strictObject({
  items: z.array(recordSchema).max(100),
  next_cursor: identity.max(256).nullable(),
  partial: z.boolean(),
});

function matchesWebOrigin(url: string, domain: string | undefined): boolean {
  if (!domain || !/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/.test(domain)
    || /\.(?:internal|local|localhost)$/.test(domain) || /[\s\\\p{C}]/u.test(url)) return false;
  const authority = /^https:\/\/([^/?#]+)/.exec(url)?.[1]?.toLowerCase();
  if (authority !== domain && authority !== `www.${domain}`) return false;
  try {
    return new URL(url).hostname === authority;
  } catch {
    return false;
  }
}

function parsePresentation(record: z.infer<typeof recordSchema>): SourcePresentation | null {
  const connection = record.metadata_json.source_connection_id;
  if (!connection || record.correction_status !== 'uncorrected') return null;
  const parsed = presentationSchema.safeParse(record.presentation);
  if (!parsed.success) return null;

  const { image, open_url, domain, kind } = parsed.data;
  if (image && (kind === 'browser' || image.event_id !== record.event_id || image.source !== record.source
    || image.connection_id !== connection || !image.asset_ref.startsWith(`source-object://${image.event_id}.`))) {
    return null;
  }
  if (open_url && (kind !== 'browser' || !matchesWebOrigin(open_url, domain))) return null;
  return parsed.data;
}

export function parseSourceRecords(payload: unknown, query: SourceRecordsQuery): SourceRecordsPage {
  const page = pageSchema.parse(payload);
  if (page.next_cursor && (!page.items.length || page.next_cursor === query.cursor)) {
    throw new Error('Invalid source history continuation');
  }
  const items = page.items.map((item) => {
    if (item.source !== query.source || (query.source_connection_id !== undefined
      && item.metadata_json.source_connection_id !== query.source_connection_id)) {
      throw new Error('Source record is outside the requested scope');
    }
    return { ...item, presentation: parsePresentation(item) };
  });
  return { ...page, items };
}
