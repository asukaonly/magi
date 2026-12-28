import { StrictMode } from 'react';
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { StreamingReply, TypedQuestion } from '@/components/demo/DemoPlayback';
import type { DemoTurn } from '@/runtime/demo/contracts';

const turn: DemoTurn = {
  id: 'train', origin: 'scripted', user: '我听了什么？',
  parts: [{ kind: 'likely', text: '应该是这首歌' }, { kind: 'respond', text: '你还记得这首歌吗？' }],
};
const reply = (answer: DemoTurn, finish: () => void) =>
  <StrictMode><StreamingReply turn={answer} finish={finish} /></StrictMode>;
const advance = (ms: number) => act(() => vi.advanceTimersByTime(ms));

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

it.each(['snapshot', 'callback', 'both'])('keeps one reading clock across a new %s', change => {
  const first = vi.fn();
  const next = change === 'snapshot' ? first : vi.fn();
  const view = render(reply(turn, first));
  advance(500);
  expect(view.container.textContent).toBe('应该是这首歌你还记');
  view.rerender(reply(change === 'callback' ? turn : structuredClone(turn), next));
  advance(50);
  expect(view.container.textContent).toBe('应该是这首歌你还记得这首');
  advance(450);
  expect(Array.from(view.container.querySelectorAll('p'), p => p.textContent)).toEqual(turn.parts.map(p => p.text));
  expect(next).toHaveBeenCalledTimes(1);
  if (first !== next) expect(first).not.toHaveBeenCalled();
  expect(vi.getTimerCount()).toBe(0);
});

it('drops the old text and pending completion when replaced or unmounted', () => {
  const finish = vi.fn();
  const view = render(reply(turn, finish));
  advance(300);
  const replacement = { ...turn, parts: [{ ...turn.parts[0], text: '另一个回答' }] };
  view.rerender(reply(replacement, finish));
  expect(view.container.textContent).toBe('');
  advance(50);
  expect(view.container.textContent).toBe('另一个');
  view.unmount();
  advance(2000);
  expect(finish).not.toHaveBeenCalled();
  expect(vi.getTimerCount()).toBe(0);
});

it('restarts an equal-length draft from the first character', () => {
  const view = render(<TypedQuestion text="还听过吗？" />);
  advance(2500);
  expect(view.container.textContent).toBe('还听过吗？');
  view.rerender(<TypedQuestion text="后来呢呀？" />);
  expect(view.container.textContent).toBe('后');
  advance(2500);
  expect(view.container.textContent).toBe('后来呢呀？');
});
