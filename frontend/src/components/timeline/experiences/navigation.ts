import { useLocation } from 'react-router';
import { z } from 'zod';
import { timelineScales } from '@/domain/timeline/calendarWindow';

const location = z.object({
  scale: z.enum(timelineScales),
  recent: z.boolean().optional(),
  episodeId: z.string().optional(), moment: z.number().optional(), eventId: z.string().optional(),
  start: z.number(), scrollTop: z.number(), focusId: z.string().optional(),
});
const state = z.object({
  calendar: location.extend({
    importJobId: z.string().min(1).max(256).optional(),
    trail: z.array(location), timezone: z.string(), topics: z.record(z.string(), z.string()).optional(),
  }).optional(),
  eventId: z.string().optional(),
  hidden: z.boolean().optional(),
  settings: z.boolean().optional(),
  fromExperience: z.string().optional(),
});
export type CalendarReturn = NonNullable<z.infer<typeof state>['calendar']>;

export function useTimelineState(): z.infer<typeof state> {
  return state.safeParse(useLocation().state).data ?? {};
}

export const experiencePath = (key: string) => `/timeline/experiences/${encodeURIComponent(key)}`;
export const draftPath = (key: string) => `/timeline/drafts/${encodeURIComponent(key)}`;
