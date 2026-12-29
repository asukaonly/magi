import { isRecord } from '@/utils/value-guards';

export const MAX_RHYTHM_SEGMENT_COUNT = 64;

export type RhythmSegmentMeta = {
  segmentIndex: number;
  segmentCount: number;
};

export const readRhythmSegmentMeta = (
  rhythmPayload: unknown,
): RhythmSegmentMeta | null => {
  if (!isRecord(rhythmPayload)) return null;
  const { segment_index: segmentIndex, segment_count: segmentCount } = rhythmPayload;
  if (
    typeof segmentIndex !== 'number' || !Number.isSafeInteger(segmentIndex)
    || typeof segmentCount !== 'number' || !Number.isSafeInteger(segmentCount)
    || segmentIndex < 0
    || segmentCount < 1
    || segmentCount > MAX_RHYTHM_SEGMENT_COUNT
    || segmentIndex >= segmentCount
  ) {
    return null;
  }
  return { segmentIndex, segmentCount };
};

export const orderCompleteRhythmItems = <T>(
  items: T[],
  getMeta: (item: T) => RhythmSegmentMeta | null,
): T[] | null => {
  if (items.length < 1 || items.length > MAX_RHYTHM_SEGMENT_COUNT) {
    return null;
  }
  let expectedCount: number | null = null;
  const byIndex = new Map<number, T>();
  for (const item of items) {
    const meta = getMeta(item);
    if (!meta) {
      return null;
    }
    if (expectedCount == null) {
      expectedCount = meta.segmentCount;
    } else if (meta.segmentCount !== expectedCount) {
      return null;
    }
    if (byIndex.has(meta.segmentIndex)) {
      return null;
    }
    byIndex.set(meta.segmentIndex, item);
  }
  if (expectedCount == null || items.length !== expectedCount) {
    return null;
  }
  const ordered: T[] = [];
  for (let index = 0; index < expectedCount; index += 1) {
    const item = byIndex.get(index);
    if (!item) {
      return null;
    }
    ordered.push(item);
  }
  return ordered;
};
