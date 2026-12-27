import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { ChapterPhotos, ExperienceCover } from '@/components/demo/DemoPhoto';
import { RecordRow } from '@/components/demo/RecordRow';
import i18n from '@/i18n';
import en from '@/i18n/locales/en/demoReader.json';
import zh from '@/i18n/locales/zh-CN/demoReader.json';
import { demoResponses } from '@/runtime/demo/contracts';
import first from '../../../demo-content/cheng/days/01.json';
import second from '../../../demo-content/cheng/days/02.json';
import third from '../../../demo-content/cheng/days/03.json';
import experiences from '../../../demo-content/cheng/experiences.json';

const collection = demoResponses.experiences.parse({ revision: 'a'.repeat(32), ...experiences });
const originals = [...first, ...second, ...third].flatMap<{ id: string; source: string }>(day => day.records);
const river = { source: 'photo', id: '1124-1652', at: '2025-11-24T16:52:00+09:00' } as const;

beforeEach(async () => { await i18n.changeLanguage('zh-CN'); });

it('only illustrates existing photo records and supplies an accessible description for every image', () => {
  const files = import.meta.glob('../assets/demo/cheng/*.webp');
  const ids = Object.keys(files).map(path => path.split('/').at(-1)?.split('.')[0]).sort();
  expect(ids).toHaveLength(12);
  expect(Object.keys(zh.photos.alt).sort()).toEqual(ids);
  expect(Object.keys(en.photos.alt).sort()).toEqual(ids);
  for (const id of ids) expect(originals.find(record => record.id === id)?.source).toBe('photo');
  render(<ChapterPhotos ids={originals.map(record => record.id)} />);
  expect(screen.getAllByRole('button', { name: /放大示例照片/ })).toHaveLength(12);
});

it('uses only cited photos for covers and reuses the same river image in both experiences', () => {
  const { container, rerender } = render(<>{collection.saved.map(item =>
    <div key={item.id}><ExperienceCover item={item} /></div>)}</>);
  expect(container.querySelectorAll('img')).toHaveLength(4);
  const sources = new Set<string>();
  for (const item of collection.saved) {
    rerender(<><ExperienceCover item={item} /><ChapterPhotos ids={item.chapters.flatMap(c => c.refs)} /></>);
    const cover = container.querySelector(':scope > img');
    if (item.id === 'release') {
      expect(container.querySelector('img')).toBeNull();
      continue;
    }
    const pictures = Array.from(container.querySelectorAll('button img'), image => image.getAttribute('src'));
    expect(pictures).toContain(cover?.getAttribute('src'));
    const image = container.querySelector('[data-demo-photo="1124-1652"] img');
    if (item.id === 'journey' || item.id === 'atlas') {
      expect(image).not.toBeNull();
      sources.add(image?.getAttribute('src') ?? '');
    }
    rerender(<ExperienceCover item={{ ...item, chapters: [] }} />);
    expect(container.querySelector('img')).toBeNull();
  }
  expect(sources.size).toBe(1);
  expect(sources.has('')).toBe(false);
});

it('keeps a missing place unknown and opens the preview independently of the original record', async () => {
  const open = vi.fn();
  render(<RecordRow record={river} showDay onClick={open} />);
  const preview = screen.getByRole('button', { name: /放大示例照片/ });
  const original = screen.getByRole('button', { name: /未记录地点/ });
  expect(original).toHaveTextContent('11/24 16:52');
  expect(original).not.toContainElement(preview);
  preview.focus();
  fireEvent.click(preview);
  const dialog = screen.getByRole('dialog', { name: '示例照片' });
  expect(within(dialog).getByRole('img')).toHaveAttribute('alt', zh.photos.alt[river.id]);
  expect(dialog).toHaveAccessibleDescription(zh.photos.note);
  expect(open).not.toHaveBeenCalled();
  fireEvent.keyDown(dialog, { key: 'Escape' });
  await waitFor(() => expect(preview).toHaveFocus());
  fireEvent.click(original);
  expect(open).toHaveBeenCalledOnce();
});

it('ignores unillustrated records, non-photos and paths outside the packaged edition', async () => {
  await i18n.changeLanguage('en');
  const { container, rerender } = render(<>
    <RecordRow record={{ ...river, id: '1122-0703' }} />
    <RecordRow record={{ ...river, source: 'note', text: 'An unrelated note' }} />
    <ChapterPhotos ids={['../cheng/1124-1652', 'https://example.org/photo.webp', 'constructor']} />
  </>);
  expect(container.querySelector('img')).toBeNull();
  rerender(<RecordRow record={river} />);
  expect(screen.getByText('No location recorded')).toBeVisible();
  expect(screen.getByRole('button', { name: /Enlarge sample photo/ })).toHaveAccessibleName(
    expect.stringContaining(en.photos.alt[river.id]));
});
