import { act, fireEvent, render, screen } from '@testing-library/react';
import { useEffect } from 'react';
import { createPortal } from 'react-dom';
import { Link, MemoryRouter, Route, Routes } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { TimelinePrivacyOutlet, TimelinePrivacyButton } from '@/components/timeline/TimelinePrivacy';
import { HistoryReader } from '@/components/timeline/HistoryReader';
import { useTimelineState } from '@/components/timeline/experiences/navigation';
import { useChatShellStore } from '@/stores';

afterEach(() => {
  useChatShellStore.setState({timelineDatesOnly:false});
  useChatShellStore.getState().resetContentState();
});

it('can cover a search directly from the active modal and unmount its input', async () => {
  await i18n.changeLanguage('en');
  const calendar = {
    start: 1704067200, timezone: 'UTC', scrollTop: 0, scale: 'month' as const, trail: [],
  };
  render(<MemoryRouter initialEntries={['/timeline']}>
    <Routes>
      <Route path="timeline" element={<TimelinePrivacyOutlet/>}>
        <Route index element={<HistoryReader onClose={vi.fn()} calendar={calendar}/>}/>
      </Route>
    </Routes>
  </MemoryRouter>);
  fireEvent.change(screen.getByRole('searchbox'), {target: {value: 'sensitive query'}});
  fireEvent.click(screen.getByRole('button', {name: 'Dates only'}));
  expect(screen.getByText('Timeline records are hidden')).toBeInTheDocument();
  expect(screen.queryByRole('dialog', {hidden: true})).not.toBeInTheDocument();
  expect(screen.queryByDisplayValue('sensitive query')).not.toBeInTheDocument();
});

it('drops the private tree and portals until explicitly unmasked, even after center reset or navigation', async () => {
  await i18n.changeLanguage('en');
  const disposed = vi.fn();
  function CalendarContent() {
    useEffect(() => () => { disposed(); }, []);
    const {calendar} = useTimelineState();
    return <>{createPortal(<p>private original</p>, document.body)}<span>{calendar?.start}</span></>;
  }
  useChatShellStore.getState().setTimelinePanel({
    rememberPosition: () => useChatShellStore.getState().setTimelinePanel({resume:{
      start:1704067200, timezone:'UTC', scrollTop:25, scale:'month', trail:[],
    }}),
  });
  render(<MemoryRouter initialEntries={['/timeline']}>
    <TimelinePrivacyButton calendar/>
    <Link to="/timeline/experiences">shelf</Link>
    <Routes>
      <Route path="timeline" element={<TimelinePrivacyOutlet/>}>
        <Route index element={<CalendarContent/>}/>
        <Route path="experiences" element={<p>private experience</p>}/>
      </Route>
    </Routes>
  </MemoryRouter>);
  expect(screen.getByText('private original')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button',{name:'Dates only'}));
  expect(disposed).toHaveBeenCalled();
  expect(screen.queryByText('private original')).not.toBeInTheDocument();
  expect(screen.getByText('Timeline records are hidden')).toBeInTheDocument();
  act(() => useChatShellStore.getState().resetContentState());
  fireEvent.click(screen.getByText('shelf'));
  expect(screen.queryByText('private experience')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', {name:'Show records'}));
  expect(screen.getByText('private experience')).toBeInTheDocument();
});
