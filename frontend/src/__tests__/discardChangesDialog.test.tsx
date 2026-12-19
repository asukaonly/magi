import { act, renderHook } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { useDiscardGuard } from '@/components/ui/discard-changes-dialog';

it('invalidates in-flight discard when ownership changes, even if the first item reopens', async () => {
  let complete = () => {};
  const beforeDiscard = vi.fn(() => new Promise<void>(resolve => { complete = resolve; }));
  const closeFirst = vi.fn();
  const { result, rerender } = renderHook(
    scope => useDiscardGuard({ scope, dirty: true, beforeDiscard }), { initialProps: 'one' },
  );
  act(() => result.current.request(closeFirst));
  act(() => {
    result.current.dialog.onDiscard();
    result.current.dialog.onDiscard();
  });
  expect(beforeDiscard).toHaveBeenCalledTimes(1);
  expect(result.current.dialog.busy).toBe(true);
  act(() => result.current.dialog.onKeep());
  expect(result.current.dialog.open).toBe(true);
  rerender('two');
  rerender('one');
  expect(result.current.dialog.open).toBe(false);
  expect(result.current.dialog.busy).toBe(false);
  await act(async () => complete());
  expect(closeFirst).not.toHaveBeenCalled();
});

it('requires a fresh intent after cancelling and blocks dismissal during writes', () => {
  const close = vi.fn();
  const navigate = vi.fn();
  const { result, rerender } = renderHook(
    busy => useDiscardGuard({ dirty: true, busy }), { initialProps: true },
  );
  act(() => result.current.request(navigate));
  expect(result.current.dialog.open).toBe(false);
  rerender(false);
  act(() => result.current.request(navigate));
  act(() => result.current.dialog.onKeep());
  act(() => result.current.request(close));
  act(() => result.current.dialog.onDiscard());
  expect(navigate).not.toHaveBeenCalled();
  expect(close).toHaveBeenCalledTimes(1);
});
