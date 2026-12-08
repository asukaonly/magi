import { act, renderHook } from '@testing-library/react';
import { expect, it } from 'vitest';
import { dispatchAppEvent } from '@/constants/events';
import { createPageSnapshots, usePageSnapshot } from '@/hooks/usePageSnapshot';
import { getRuntimeGeneration, resetRuntimeInitialization } from '@/runtime/config';

it.each(['content', 'center'])('accepts new reads after an empty snapshot %s reset without remounting', kind => {
  const store = createPageSnapshots('empty');
  const hook = renderHook(() => usePageSnapshot(store, 'scope'));
  const oldRead = hook.result.current[1];
  act(() => {
    if (kind === 'center') resetRuntimeInitialization();
    else {
      dispatchAppEvent.memoryClearStarted();
      dispatchAppEvent.memoryClearFailed('Clear failed');
    }
  });
  act(() => hook.result.current[1]('fresh'));
  act(() => oldRead('stale'));
  expect(hook.result.current[0]).toBe('fresh');
});

it('does not change cache eviction order during render', () => {
  const store = createPageSnapshots('empty', 2);
  const owner = getRuntimeGeneration();
  store.cache.set('oldest', 'one', owner);
  store.cache.set('second', 'two', owner);
  const hook = renderHook(() => usePageSnapshot(store, 'oldest'));
  expect(hook.result.current[0]).toBe('one');
  hook.rerender();
  store.cache.set('third', 'three', owner);
  expect(store.cache.peek('oldest')).toBeUndefined();
  expect(store.cache.peek('second')).toBe('two');
});
