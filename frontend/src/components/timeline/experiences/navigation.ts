import { useLocation } from 'react-router';
import { z } from 'zod';

const location = z.object({
  scale: z.enum(['month', 'week', 'day', 'hour']),
  start: z.number(), scrollTop: z.number(), focusId: z.string().optional(),
});
const state = z.object({
  calendar: location.extend({
    trail: z.array(location), timezone: z.string(), topics: z.record(z.string(), z.string()).optional(),
  }).optional(),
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
