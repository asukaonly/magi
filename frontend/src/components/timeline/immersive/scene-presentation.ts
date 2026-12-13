import type { TimelineClusterBlock } from '@/api/modules/timeline';

export function cleanText(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

export function readableText(value: unknown): string {
  const text = cleanText(value);
  if (/^(?:activity|event|memory|user|coding_assistant)$/i.test(text)) return '';
  if (/(?:^|[ ,、])(?:entity|site|user|episode|cluster):|^[a-f0-9]{16,}$/i.test(text)) return '';
  if (/^(?:codex|claude.code)[ _-]agent[ _-]history$/i.test(text)) return '';
  if (/^(?:(?:Codex|Claude Code) conversed\s*)?<(?:environment_context|skills_instructions|external_codex_apps_|INSTRUCTIONS)/i.test(text)) return '';
  return text;
}

export function sceneTitle(cluster: TimelineClusterBlock, fallback: string): string {
  const customTitle = cleanText(cluster.user_label);
  if (customTitle) return customTitle;
  const recordTitle = readableText(cluster.record_title);
  if (recordTitle && recordTitle !== fallback) return recordTitle;
  const label = readableText(cluster.label);
  const normalize = (text: string) => text.toLowerCase().replace(/[\s_-]+/g, '_');
  const key = normalize(label);
  const generic = !label || (isMediaSource(cluster.source_types?.[0]) && key.split('、').every(isMediaSource))
    || cluster.label_is_themeable === false || key === 'conversation'
    || key === normalize(fallback) || cluster.source_types?.some(source => normalize(source) === key);
  if (!generic) return label;
  return readableText(cluster.summary) || readableText(cluster.slice_narrative) || fallback;
}

export function isMediaSource(source?: string) {
  return source === 'music' || source === 'netease_music' || source === 'system_media';
}

/** Keep visit information while removing the repeated page heading. */
export function recordDetail(title: string, summary: string, source: string): string {
  const text = readableText(summary);
  if (!text || title === text) return '';
  if (source === 'chrome_history' && title && text.startsWith(title)) {
    const visits = /^[(（](\d+ visits|访问 \d+ 次)[)）]$/.exec(text.slice(title.length).trim());
    if (visits) return visits[1];
  }
  return text;
}

export function sceneBody(cluster: TimelineClusterBlock, title: string): string {
  const source = cluster.source_types?.[0];
  const authored = [cleanText(cluster.user_note), readableText(cluster.slice_narrative)]
    .find(text => text && text !== title);
  if (authored) return authored;
  if (title === cluster.record_title && cluster.event_count > 1 && (isMediaSource(source) || source === 'chrome_history')) return '';
  return recordDetail(title, cluster.summary, source);
}

export function sceneChapter(cluster: TimelineClusterBlock): string {
  return cluster.experience_chapter_id ? cleanText(cluster.experience_chapter_title) : '';
}

export function formatClock(timestamp: number): string {
  return new Date(timestamp * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
}

export function httpUrl(value: unknown): string | null {
  try {
    const url = new URL(cleanText(value));
    return ['http:', 'https:'].includes(url.protocol) ? url.href : null;
  } catch { return null; }
}


export function hasOriginal(row: TimelineClusterBlock, id: string): boolean {
  return Boolean(row.source_event_ids?.includes(id) || row.representative_event_ids?.includes(id)
    || row.experiences?.some(item => item.event_id === id));
}
