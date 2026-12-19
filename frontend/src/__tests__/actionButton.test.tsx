import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { Button } from '@/components/ui/button';
import { IconActionButton } from '@/components/ui/icon-action-button';

it('keeps the action name while pending and respects the caller disabled state afterward', async () => {
  const user = userEvent.setup();
  const submit = vi.fn();
  const renderAction = (busy: boolean, disabled = false) => (
    <Button size="xs" busy={busy} disabled={disabled} onClick={submit}>Save</Button>
  );
  const { rerender } = render(renderAction(true));
  const button = screen.getByRole('button', { name: 'Save' });
  expect(button).toHaveAttribute('aria-busy', 'true');
  await user.click(button);
  expect(submit).not.toHaveBeenCalled();
  rerender(renderAction(false, true));
  expect(button).toBeDisabled();
  rerender(renderAction(false));
  await user.click(button);
  expect(submit).toHaveBeenCalledOnce();
});

it('labels compact icon controls and keeps slotted navigation a single link', () => {
  render(<>
    <IconActionButton size="icon-sm" label="Dismiss" icon={<span />} />
    <Button asChild><a href="/memory">Browse</a></Button>
  </>);
  expect(screen.getByRole('button', { name: 'Dismiss' })).toHaveAttribute('type', 'button');
  expect(screen.getAllByRole('button')).toHaveLength(1);
  expect(screen.getByRole('link', { name: 'Browse' })).toHaveAttribute('href', '/memory');
});
