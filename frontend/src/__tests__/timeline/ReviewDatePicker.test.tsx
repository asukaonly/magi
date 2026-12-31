import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ReviewDatePicker } from '@/components/timeline/immersive/ReviewDatePicker';
import { monthKeyForDate } from '@/domain/timeline/calendarWindow';
import i18n from '@/i18n';
import { useChatShellStore } from '@/stores';

function openReview(scale: 'day' | 'week' | 'month', start: Date, calendar = start) {
  const onSelectFromDateInput = vi.fn();
  useChatShellStore.getState().setTimelinePanel({
    scale,
    monthForCalendar: monthKeyForDate(calendar.getTime() / 1000),
    viewportStart: start.getTime() / 1000,
    onSelectFromDateInput,
  });
  render(<ReviewDatePicker dateLabel="Review date" />);
  fireEvent.click(screen.getByRole('button', { name: 'Review date' }));
  return onSelectFromDateInput;
}

describe('ReviewDatePicker', () => {
  const previousPanel = useChatShellStore.getState().timelinePanel;
  const previousLanguage = i18n.language;

  beforeEach(async () => {
    await i18n.changeLanguage('en');
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date(2026, 4, 13, 11, 30));
  });

  afterEach(async () => {
    vi.useRealTimers();
    useChatShellStore.setState({ timelinePanel: previousPanel });
    await i18n.changeLanguage(previousLanguage);
  });

  it('keeps the selected day in place when a future date is unavailable', () => {
    const select = openReview('day', new Date(2026, 4, 11));
    const future = screen.getByText('14');
    expect(future).toBeDisabled();
    fireEvent.click(future);
    expect(select).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('13'));
    expect(select).toHaveBeenCalledWith('2026-05-13');
  });

  it('allows a week crossing the new year but not the week after it', () => {
    vi.setSystemTime(new Date(2026, 0, 1, 8));
    const select = openReview('week', new Date(2025, 11, 22));
    fireEvent.click(screen.getByRole('button', { name: 'Next month' }));
    expect(screen.getByRole('button', { name: 'Next month' })).toBeDisabled();
    expect(screen.getByRole('button', { name: /Jan 5.*Jan 11/ })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: /Dec 29.*Jan 4/ }));
    expect(select).toHaveBeenCalledWith('2026-W01');
  });

  it('opens the current calendar year when the recent range starts in December', () => {
    const today = new Date(2026, 0, 6);
    vi.setSystemTime(today);
    const select = openReview('month', new Date(2025, 11, 8), today);
    expect(screen.getByRole('button', { name: 'Next year' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Jan' }));
    expect(select).toHaveBeenCalledWith('2026-01');
  });

  it('limits month selection and year navigation to the present', () => {
    const select = openReview('month', new Date(2025, 11, 1));
    fireEvent.click(screen.getByRole('button', { name: 'Next year' }));
    expect(screen.getByRole('button', { name: 'Next year' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Jun' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'May' }));
    expect(select).toHaveBeenCalledWith('2026-05');
  });
});
