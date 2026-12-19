import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { Checkbox } from '@/components/ui/checkbox';

it('keeps native labels, keyboard changes, disabled state and form submission', async () => {
  const user = userEvent.setup();
  const changed = vi.fn();
  render(<form aria-label="Preferences">
    <label><Checkbox name="sources" value="history" onChange={event => changed(event.target.checked)} />History</label>
    <label><Checkbox name="sources" value="photo" disabled onChange={changed} />Photos</label>
  </form>);
  const history = screen.getByRole('checkbox', {name: 'History'});
  await user.tab();
  expect(history).toHaveFocus();
  await user.keyboard(' ');
  expect(history).toBeChecked();
  expect(changed).toHaveBeenCalledWith(true);
  const form = screen.getByRole<HTMLFormElement>('form');
  expect(new FormData(form).getAll('sources')).toEqual(['history']);
  await user.click(screen.getByText('History'));
  expect(history).not.toBeChecked();
  await user.click(screen.getByText('Photos'));
  expect(changed).toHaveBeenCalledTimes(2);
});
