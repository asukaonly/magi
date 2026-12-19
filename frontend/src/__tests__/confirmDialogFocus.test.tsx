import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { expect, it, vi } from 'vitest';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';

function Confirmation({ handoff, remove }: { handoff?: (event: Event) => void; remove?: boolean }) {
  const [open, setOpen] = useState(false);
  const [revision, setRevision] = useState(0);
  return <>
    <button key={revision} onClick={() => setOpen(true)}>Open</button>
    <button>Destination</button>
    <ConfirmDialog
      open={open}
      title="Confirm change"
      confirmLabel="Accept"
      cancelLabel="Cancel"
      onCancel={() => setOpen(false)}
      onConfirm={() => {
        if (remove) setRevision(revision + 1);
        setOpen(false);
      }}
      onCloseAutoFocus={handoff}
    />
  </>;
}

it('returns focus to the original trigger after Escape', async () => {
  const user = userEvent.setup();
  render(<Confirmation />);
  const opener = screen.getByRole('button', { name: 'Open' });
  await user.click(opener);
  await user.keyboard('{Escape}');
  await waitFor(() => expect(opener).toHaveFocus());
});

it('respects a caller handling its own focus handoff', async () => {
  const user = userEvent.setup();
  const handoff = vi.fn((event: Event) => {
    event.preventDefault();
    screen.getByText('Destination').focus();
  });
  render(<Confirmation handoff={handoff} />);
  await user.click(screen.getByText('Open'));
  await user.click(screen.getByText('Accept'));
  await waitFor(() => expect(handoff).toHaveBeenCalledOnce());
  expect(screen.getByText('Destination')).toHaveFocus();
});

it('does not focus a disconnected trigger or its replacement', async () => {
  const user = userEvent.setup();
  const handoff = vi.fn();
  render(<Confirmation handoff={handoff} remove />);
  const opener = screen.getByText('Open');
  await user.click(opener);
  await user.click(screen.getByText('Accept'));
  expect(opener.isConnected).toBe(false);
  await waitFor(() => expect(handoff).toHaveBeenCalledOnce());
  expect(screen.getByText('Open')).not.toHaveFocus();
});
