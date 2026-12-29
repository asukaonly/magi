import { Eye, EyeOff } from 'lucide-react';
import { Outlet, useLocation } from 'react-router';
import { useTranslation } from 'react-i18next';
import { Calendar } from '@/components/ui/calendar';
import { useAppNavigate } from '@/hooks/useAppNavigate';
import { useChatShellStore } from '@/stores';
import { createDefaultTimelinePanel } from '@/stores/chat-shell';
import { useTimelineState, type CalendarReturn } from './experiences/navigation';

export function TimelinePrivacyButton({ calendar }: { calendar: boolean }) {
  const { t } = useTranslation('app');
  const navigate = useAppNavigate();
  const current = useTimelineState();
  const location = useLocation();
  const masked = useChatShellStore(state => state.timelineDatesOnly);
  const label = t(masked ? 'timeline.privacy.show' : 'timeline.privacy.hide');
  const Icon = masked ? Eye : EyeOff;
  // Draft editors have their own unsaved work. Mask from the reading surface.
  if (!masked && !calendar) return null;
  return <button type="button" title={label} aria-label={label} aria-pressed={masked}
    onMouseDown={event => event.stopPropagation()}
    className="inline-flex shrink-0 items-center gap-1.5 rounded-md px-2 py-1.5 text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
    onClick={() => {
      if (!masked) {
        const {timelinePanel} = useChatShellStore.getState();
        timelinePanel.rememberPosition?.();
        const {resume} = useChatShellStore.getState().timelinePanel;
        if (resume) navigate(location.pathname, {replace: true, state: {...current, calendar: resume}});
        useChatShellStore.setState({
          timelineDatesOnly: true,
          timelinePanel: {...createDefaultTimelinePanel(), resume, shelf: timelinePanel.shelf},
        });
      } else {
        useChatShellStore.setState({timelineDatesOnly: false});
      }
    }}>
    <Icon className="size-4" aria-hidden="true"/><span className="hidden min-[1060px]:inline">{label}</span>
  </button>;
}

function DatesOnly() {
  const {t} = useTranslation('app');
  const navigate = useAppNavigate();
  const {calendar} = useTimelineState();
  const today = new Date();
  const selected = calendar ? new Date((calendar.moment ?? calendar.start) * 1000) : today;
  return <main className="flex h-full flex-col items-center overflow-auto bg-[hsl(var(--chat-surface))] px-4 pt-[10vh]">
    <h1 className="mb-3 inline-flex items-center gap-2 text-sm text-muted-foreground">
      <EyeOff aria-hidden="true" className="size-4"/>{t('timeline.privacy.hidden')}
    </h1>
    <Calendar mode="single" selected={selected} toDate={today} disabled={{after:today}} onSelect={date => {
      if (!date) return;
      const start = date.getTime() / 1000;
      const next: CalendarReturn = {
        scale: 'day', start, moment:start, scrollTop:0, trail:[],
        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      };
      useChatShellStore.getState().setTimelinePanel({resume:next});
      navigate('/timeline', {replace:true, state:{calendar:next}});
    }}/>
  </main>;
}

/** Unmount the private reader and its portals so late network responses cannot uncover it. */
export function TimelinePrivacyOutlet() {
  const masked = useChatShellStore(state => state.timelineDatesOnly);
  return masked ? <DatesOnly/> : <Outlet/>;
}
