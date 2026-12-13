import { useState } from 'react';
import { experienceApi, type ExperienceDetail } from '@/api/modules/timelineExperiences';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';

type Page = Awaited<ReturnType<typeof experienceApi.evidence>> & { boundary?: string };
type Direction = 'start' | 'earlier' | 'later';
type Section = ExperienceDetail['reading_sections'][number];

// The reader is keyed by detail version. A fresh detail unmounts all old page cursors.
export function useChapterWindow(item: ExperienceDetail, section: Section, active?: string) {
  const begin = useRequestOwner();
  const [page, setPage] = useState<Page>();
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState<Direction>();
  const close = () => {
    begin('chapter');
    setLoading(false);
    setFailed(undefined);
    setPage(undefined);
  };
  useTimelineInvalidation(close);

  const load = async (direction: Direction) => {
    if (loading) return;
    const current = begin('chapter');
    const cursor = direction === 'earlier' ? page?.previous_cursor : page?.next_cursor;
    const focus = direction === 'start' && section.records.some(record => record.event_id === active)
      ? active : undefined;
    setLoading(true);
    setFailed(undefined);
    try {
      const next = await experienceApi.evidence(
        item.experience_id, item.version, item.status === 'hidden', cursor ?? undefined, section.chapter_id, focus,
      );
      if (!current()) return;
      if (page && direction === 'earlier') {
        setPage({...page, previous_cursor: next.previous_cursor, boundary: next.items.at(-1)?.event_id,
          items: [...next.items, ...page.items]});
      } else if (page && direction === 'later') {
        setPage({...page, next_cursor: next.next_cursor, boundary: next.items[0]?.event_id,
          items: [...page.items, ...next.items]});
      } else {
        setPage(next);
      }
    } catch {
      if (current()) setFailed(direction);
    } finally {
      if (current()) setLoading(false);
    }
  };
  return {page, loading, failed, close, load};
}
