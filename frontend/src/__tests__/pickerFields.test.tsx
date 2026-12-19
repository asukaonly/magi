import { SelectField } from '@/components/config-forms/fields';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog';
import { OverlaySurfaceProvider } from '@/components/ui/overlay-surface';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';

import { DateTimeField } from '@/components/ui/date-time-field';
import { ChoiceField } from '@/components/ui/select';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key, i18n: {language:'en'} }) }));

it('allows an explicit empty option and skips disabled choices with the keyboard', async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(<ChoiceField ariaLabel="Project" value="v:" options={[
    { value: '', label: 'None' }, { value: 'x', label: 'Hidden', disabled: true }, { value: 'v:', label: 'First' },
  ]} onChange={onChange} />);
  const field = screen.getByRole('combobox', {name: 'Project'});
  expect(field).toHaveTextContent('First');
  field.focus();
  await user.keyboard(' ');
  await screen.findByRole('option', {name: 'None'});
  await user.keyboard('{ArrowUp}');
  await user.keyboard('{Enter}');
  expect(onChange).toHaveBeenCalledWith('');
});

it('keeps edits local until applied, rejects invalid local times and supports minute precision', async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(<DateTimeField label="Reminder" mode="datetime-local" value="2030-04-01T06:03" onChange={onChange} />);
  const trigger = screen.getByRole('button', {name: 'Reminder'});
  await user.click(trigger);
  expect(screen.getByRole('dialog', { name: 'Reminder' })).toHaveClass(
    'max-h-(--radix-popover-content-available-height)', 'overflow-y-auto',
  );
  const time = screen.getByLabelText('controls.time');
  fireEvent.change(time, {target:{value:'24:00'}});
  expect(screen.getByRole('button', {name: 'controls.apply'})).toBeDisabled();
  await user.keyboard('{Escape}');
  expect(onChange).not.toHaveBeenCalled();
  expect(trigger).toHaveFocus();
  await user.click(trigger);
  expect(screen.getByLabelText('controls.time')).toHaveValue('06:03');
  fireEvent.change(screen.getByLabelText('controls.time'), {target:{value:'07:37'}});
  await user.click(screen.getByRole('button', {name: 'controls.apply'}));
  expect(onChange).toHaveBeenCalledWith('2030-04-01T07:37');
});

it('checks typed calendar days and bounds, including explicit clearing', async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(<DateTimeField label="Due" min="2028-02-01" max="2028-03-01" value="2028-02-21" onChange={onChange} />);
  const trigger = screen.getByRole('button', {name: 'Due'});
  await user.click(trigger);
  const date = screen.getByLabelText('controls.date');
  for (const value of ['2028-02-30', '2028-01-31', '2028-03-02']) {
    fireEvent.change(date, {target: {value}});
    expect(screen.getByRole('button', {name: 'controls.apply'})).toBeDisabled();
  }
  fireEvent.change(date, {target: {value:'2028-02-29'}});
  await user.click(screen.getByRole('button', {name: 'controls.apply'}));
  expect(onChange).toHaveBeenCalledWith('2028-02-29');
  await user.click(trigger);
  await user.click(screen.getByRole('button', {name: 'controls.clear'}));
  expect(onChange).toHaveBeenLastCalledWith('');
});

it('inherits the closest reading surface through two portals and closes one layer with Escape', async () => {
  const user = userEvent.setup();
  const { container } = render(
    <OverlaySurfaceProvider value="memory-theme-surface">
      <Dialog open>
        <DialogContent surface="timeline-reading-surface" aria-describedby={undefined}>
          <DialogTitle>History</DialogTitle>
          <SelectField ariaLabel="Period" searchable searchThreshold={0}
            options={[{ label: 'First', value: 'first' }]} />
        </DialogContent>
      </Dialog>
    </OverlaySurfaceProvider>
  );
  const trigger = screen.getByRole('button', { name: 'Period' });
  await user.click(trigger);
  const menu = await screen.findByRole('dialog', { name: 'Period' });
  expect(container).not.toContainElement(menu);
  expect(menu).toHaveClass('timeline-reading-surface', 'magi-floating');
  expect(menu).not.toHaveClass('memory-theme-surface');
  expect(menu).not.toHaveClass('overflow-y-auto');
  await user.keyboard('{Escape}');
  expect(screen.getByRole('dialog', { name: 'History' })).toBeVisible();
  expect(trigger).toHaveFocus();
});
