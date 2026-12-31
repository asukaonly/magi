import { z } from 'zod';
import { recentAlbumWindow } from '@/domain/timeline/calendarWindow';
import { api, unwrapGatewayPayload } from '../client';
import { experienceImageSchema } from './timelineExperiences';

const id = z.string().trim().min(1);
const account = z.object({source:id, connection_id:id}).strict();
const point = z.object({
  event_id:id, timestamp:z.number().finite(), label:z.string().max(100),
  section:z.enum(['overview','code','reviews','issues','changes','releases','checks','docs']).nullable(),
}).strict();
const cue = z.object({
  kind:z.enum(['music','genre','project','reading']),
  baseline:z.enum(['higher','familiar']).nullable(),
  count:z.number().int().min(2).max(4800),
  days:z.number().int().min(1).max(31),
  distinct:z.number().int().positive(),
  link:z.object({relation:z.enum(['return','change','span']), first:point, last:point}).strict(),
}).strict();
const item = z.object({
  event_id:id, timestamp:z.number().finite(), source:id, text:z.string().max(540),
  kind:z.enum(['saved','note','words','experience','activity']), experience_id:id.nullable(),
  photo:experienceImageSchema.nullable(), cue:cue.nullable(),
}).strict();
const clips = z.array(item).max(4);
const view = z.object({
  start:z.number().finite(), end:z.number().finite(), partial:z.boolean(),
  items:clips, comparison:clips.nullable(), photo_accounts:z.array(account),
  offer:z.object({
    token:z.string().min(32).max(100), recipient:id.max(160), local:z.boolean(),
    count:z.number().int().positive().max(80), rounds:z.union([z.literal(1),z.literal(2)]),
  }).strict().nullable(),
}).strict();

export type AlbumView = z.infer<typeof view>;
export type AlbumItem = z.infer<typeof item>;
export type PhotoAccount = z.infer<typeof account>;
export type AlbumDates = {month:string; recent_through?:never} | {month?:never; recent_through:string};
export type AlbumScope = AlbumDates & {
  timezone:string; include_chat:boolean; include_web:boolean; compare_history:boolean; import_job_id?:string; photos:PhotoAccount[];
};
export type AlbumAction = {intent:'read'|'prepare'} | {intent:'select'|'compare'; token:string};

function validCue(row: AlbumItem, scope: AlbumScope, end: number): boolean {
  const browser = /^(browser|.*[-_]history)$/i.test(row.source);
  const music = /^(netease_music|music|apple_music|spotify|qq_music)$/.test(row.source);
  if (!row.cue) return !browser && !music;
  const {kind, link, count, days, distinct} = row.cue;
  const {relation, first, last} = link;
  const web = kind === 'project' || kind === 'reading';
  if (row.kind !== 'activity' || row.photo || row.experience_id || scope.import_job_id ||
      (row.cue.baseline && (!scope.compare_history || days < 2)) ||
      (browser && !web) || (music && web) || (web && !scope.include_web) ||
      ['manual_entry','note','history_import','chat'].includes(row.source) ||
      first.event_id !== row.event_id || first.timestamp !== row.timestamp ||
      last.event_id === first.event_id || last.timestamp <= first.timestamp || last.timestamp >= end ||
      days > count || distinct > count) return false;
  if (web) {
    const validVersion = (text: string) => !text || /^v?\d{1,4}\.\d{1,4}\.\d{1,4}$/.test(text);
    const validSection = (p:typeof first) => kind === 'reading'
      ? p.section === 'docs' && !p.label
      : !!p.section && p.section !== 'docs' && (!p.label || p.section === 'releases');
    return days >= 2 && (distinct >= 2 || (kind === 'reading' && days >= 3)) && relation !== 'return' &&
      validSection(first) && validSection(last) &&
      /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,47}$/.test(row.text) &&
      validVersion(first.label) && validVersion(last.label) &&
      (relation !== 'change' || (!!first.label && !!last.label && first.label !== last.label));
  }
  return first.section === null && last.section === null && !!first.label.trim() && !!last.label.trim() && relation !== 'change' &&
    (relation !== 'return' || first.label === last.label);
}

export async function requestAlbum(
  scope: AlbumScope, action: AlbumAction, start: number, end: number, signal: AbortSignal,
): Promise<AlbumView> {
  if (scope.recent_through) {
    const recent = recentAlbumWindow();
    if (scope.compare_history || scope.import_job_id || recent.through !== scope.recent_through ||
        recent.start !== start || recent.end !== end) {
      throw new Error('Invalid rolling review scope');
    }
  }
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
      if (!validCue(row,scope,end) || seen.has(row.event_id) ||
        (row.cue && seen.has(row.cue.link.last.event_id)) || row.timestamp < previous || row.timestamp >= end ||
        (scope.import_job_id && row.source !== 'history_import') ||
        (words && !scope.include_chat && (action.intent !== 'read' || row.kind !== 'saved')) ||
        (!image && !row.text.trim()) ||
        (image && (action.intent !== 'read' || image.event_id !== row.event_id ||
          image.source !== row.source || image.timestamp !== row.timestamp ||
          !scope.photos.some(p => p.source === image.source && p.connection_id === image.connection_id)))) {
        throw new Error('Unexpected monthly original');
      }
      seen.add(row.event_id);
      if (row.cue) seen.add(row.cue.link.last.event_id);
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
  selected: count,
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
