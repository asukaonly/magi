import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { PortraitAddFactRow } from '@/components/memory/portrait/PortraitAddFactRow';
import { manualEntriesApi } from '@/api/modules/manualEntries';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/api/modules/manualEntries', () => ({ manualEntriesApi: { create: vi.fn() } }));
beforeEach(() => vi.clearAllMocks());

it('waits for a deliberate Enter after composition ends before creating a memory entry', async () => {
  render(<PortraitAddFactRow />);
  const input = screen.getByRole('textbox');
  fireEvent.change(input, { target: { value: '我喜欢mi' } });
  fireEvent.compositionStart(input);
  fireEvent.keyDown(input, { key: 'Enter', keyCode: 13 });
  expect(manualEntriesApi.create).not.toHaveBeenCalled();
  fireEvent.compositionEnd(input);
  fireEvent.keyDown(input, { key: 'Enter', keyCode: 229 });
  fireEvent.keyDown(input, { key: 'Enter', isComposing: true });
  expect(manualEntriesApi.create).not.toHaveBeenCalled();
  fireEvent.change(input, { target: { value: '我喜欢米饭' } });
  fireEvent.keyDown(input, { key: 'Enter', keyCode: 13 });
  await waitFor(() => expect(manualEntriesApi.create).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ body: '我喜欢米饭' })));
});

it('uses the primary button colors when a fact is ready to submit', () => {
  render(<PortraitAddFactRow />);
  const input = screen.getByRole('textbox');
  fireEvent.change(input, { target: { value: '   ' } });
  expect(screen.queryByRole('button')).not.toBeInTheDocument();

  fireEvent.change(input, { target: { value: 'I play the piano' } });
  const submit = screen.getByRole('button', { name: 'memory.portrait.addFact.submit' });
  expect(submit).toHaveClass('bg-primary', 'text-primary-foreground');
  expect(submit).not.toHaveClass('text-[hsl(var(--memory-muted))]');
});

it('fills and focuses the draft when a starter prompt is selected', () => {
  render(<PortraitAddFactRow showStarterPrompts />);
  expect(screen.getAllByRole('button')).toHaveLength(3);
  const prompt = 'memory.portrait.addFact.prompts.preferences';
  fireEvent.click(screen.getByRole('button', { name: prompt }));

  const input = screen.getByRole('textbox');
  expect(input).toHaveValue(prompt);
  expect(input).toHaveFocus();
  expect(screen.getByRole('button', { name: 'memory.portrait.addFact.submit' })).toBeEnabled();
  expect(screen.queryByRole('button', { name: prompt })).not.toBeInTheDocument();
  expect(manualEntriesApi.create).not.toHaveBeenCalled();
});

it('keeps an unfinished note when focusing to supplement an incomplete target', () => {
  const view = render(<PortraitAddFactRow />);
  const input = screen.getByRole('textbox');
  fireEvent.change(input, { target: { value: 'Existing draft' } });
  view.rerender(<PortraitAddFactRow prefillRequest={{ id: 1 }} />);
  expect(input).toHaveFocus();
  expect(input).toHaveValue('Existing draft');
});
