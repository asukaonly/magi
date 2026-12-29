import { z } from 'zod';
import { api, unwrapGatewayPayload } from '../client';
import { experienceImageSchema } from './timelineExperiences';

const id = z.string().trim().min(1);
const account = z.object({source:id, connection_id:id}).strict();
const item = z.object({
  event_id:id, timestamp:z.number().finite(), source:id, text:z.string().max(540),
  kind:z.enum(['saved','note','words','experience','activity']), experience_id:id.nullable(),
  photo:experienceImageSchema.nullable(),
}).strict();
const clips = z.array(item).max(4);
const view = z.object({
  start:z.number().finite(), end:z.number().finite(), partial:z.boolean(),
  items:clips, comparison:clips.nullable(), photo_accounts:z.array(account),
  offer:z.object({
    token:z.string().min(32).max(100), recipient:id.max(160), local:z.boolean(),
    count:z.number().int().positive().max(80),
  }).strict().nullable(),
}).strict();

export type AlbumView = z.infer<typeof view>;
export type AlbumItem = z.infer<typeof item>;
export type PhotoAccount = z.infer<typeof account>;
export type AlbumScope = {
  month:string; timezone:string; include_chat:boolean; import_job_id?:string; photos:PhotoAccount[];
};
export type AlbumAction = {intent:'read'|'prepare'} | {intent:'select'|'compare'; token:string};

export async function requestAlbum(
  scope: AlbumScope, action: AlbumAction, start: number, end: number, signal: AbortSignal,
): Promise<AlbumView> {
  const response = await api.post('/timeline/album', {...scope,...action}, {signal, timeout:60_000});
  const result = view.parse(unwrapGatewayPayload(response));
  if (result.start !== start || result.end !== end || end <= start ||
    (action.intent === 'compare') !== (result.comparison !== null) ||
    (action.intent === 'prepare' ? result.items.length : result.offer !== null)) {
    throw new Error('Unexpected monthly reading scope');
  }
  for (const batch of [result.items, result.comparison ?? []]) {
    const seen = new Set<string>();
    let previous = start;
    for (const row of batch) {
      const image = row.photo;
      const words = row.source === 'chat' || row.source === 'history_import';
      if (seen.has(row.event_id) || row.timestamp < previous || row.timestamp >= end ||
        (scope.import_job_id && row.source !== 'history_import') ||
        (words && !scope.include_chat && (action.intent !== 'read' || row.kind !== 'saved')) ||
        (!image && !row.text.trim()) ||
        (image && (action.intent !== 'read' || image.event_id !== row.event_id ||
          image.source !== row.source || image.timestamp !== row.timestamp ||
          !scope.photos.some(p => p.source === image.source && p.connection_id === image.connection_id)))) {
        throw new Error('Unexpected monthly original');
      }
      seen.add(row.event_id);
      previous = row.timestamp;
    }
  }
  return result;
}

export const referenceLimit = 12;
const count = z.number().int().min(0).max(referenceLimit);
const coverage = z.object({
  references: count,
  unavailable: count,
  excluded: count,
  missed: count,
  preview: count,
  candidates: count,
  selected: count.max(4),
  permitted: count,
  shortlisted: count,
  partial: z.boolean(),
}).strict();
export type AlbumCoverage = z.infer<typeof coverage>;

export async function checkAlbumCoverage(scope: AlbumScope, references: string[], signal: AbortSignal) {
  if (scope.import_job_id || !references.length || references.length > referenceLimit ||
      new Set(references).size !== references.length || references.some(key => !key.trim())) {
    throw new Error('Unexpected reference selection');
  }
  const response = await api.post('/timeline/album', {...scope, intent: 'check', references}, {signal});
  const result = coverage.parse(unwrapGatewayPayload(response));
  const {unavailable, excluded, missed, candidates, selected, permitted, shortlisted} = result;
  if (result.references !== references.length || unavailable + excluded + missed + candidates !== references.length ||
      result.preview > candidates + missed || selected > candidates || permitted > candidates || shortlisted > permitted) {
    throw new Error('Unexpected coverage counts');
  }
  return result;
}

const monthList = z.object({
  months:z.array(z.string().regex(/^\d{4}-(?:0[1-9]|1[0-2])$/)).max(1200), partial:z.boolean(),
}).strict();
export async function importMonths(jobId: string, timezone: string, signal:AbortSignal) {
  const response = await api.post('/timeline/album/imports',{job_id:jobId,timezone},{signal});
  return monthList.parse(unwrapGatewayPayload(response));
}
