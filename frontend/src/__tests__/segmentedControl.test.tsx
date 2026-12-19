import { useState } from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { SegmentedControl } from '@/components/ui/segmented-control';

function Group({ label }: { label: string }) {
  const [value, setValue] = useState('left');
  return <SegmentedControl label={label} options={[
    { value: 'left', label: 'Left' },
    { value: 'middle', label: 'Middle', disabled: true },
    { value: 'right', label: 'Right' },
  ]} value={value} onChange={setValue}/>;
}

it('supports arrow keys without changing another group or activating a disabled option', async () => {
  const user = userEvent.setup();
  render(<><Group label="First" /><Group label="Second" /></>);
  const [first, second] = screen.getAllByRole('radio', { name: 'Left' });
  await user.tab();
  expect(first).toHaveFocus();
  await user.keyboard('{ArrowRight}');
  expect(screen.getAllByRole('radio', { name: 'Right' })[0]).toBeChecked();
  expect(second).toBeChecked();
});
