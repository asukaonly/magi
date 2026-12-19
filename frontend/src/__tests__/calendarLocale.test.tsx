import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it } from 'vitest';
import i18n from '@/i18n';
import { Calendar } from '@/components/ui/calendar';

const historicalDay = new Date(2021, 11, 24);
afterEach(async () => { await act(async () => { await i18n.changeLanguage('en'); }); });

it('opens on the selected historical day and preserves navigation on language changes', async () => {
  await i18n.changeLanguage('zh-CN');
  const user = userEvent.setup();
  render(<Calendar mode="single" selected={historicalDay} />);
  expect(screen.getByText('2021年12月')).toBeVisible();
  expect(screen.getByText('24')).toHaveAttribute('aria-selected', 'true');
  expect(screen.getAllByRole('columnheader')[0]).toHaveTextContent('一');
  await user.click(screen.getByRole('button', { name: '下个月' }));
  expect(screen.getByText('2022年1月')).toBeVisible();
  await act(async () => { await i18n.changeLanguage('en'); });
  expect(screen.getByText('January 2022')).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Previous month' }));
  expect(screen.getByText('December 2021')).toBeVisible();
});

it('lets callers control the displayed month independently of selection', async () => {
  await i18n.changeLanguage('en');
  render(<Calendar mode="single" selected={historicalDay} month={new Date(2010, 8, 1)} />);
  expect(screen.getByText('September 2010')).toBeVisible();
});
