import { createInstance } from 'i18next';
import { describe, expect, it } from 'vitest';
import en from '@/i18n/locales/en/app.json';
import zh from '@/i18n/locales/zh-CN/app.json';
import { getMemorySourceLabel } from '@/utils/memory-source-copy';

describe('memory source labels', () => {
  it.each([['en', 'Summaries', 'Photo library'], ['zh-CN', '总结', '照片库']])('names summary sources in %s', async (language, expected, photos) => {
    const i18n = createInstance();
    await i18n.init({ lng: language, defaultNS: 'app', resources: { en: { app: en }, 'zh-CN': { app: zh } } });
    expect(getMemorySourceLabel(i18n.t.bind(i18n), 'memory_summary')).toBe(expected);
    expect(getMemorySourceLabel(i18n.t.bind(i18n), 'photo_library_apple_photos')).toBe(photos);
    expect(getMemorySourceLabel(i18n.t.bind(i18n), 'synthetic_validation')).toBe('synthetic_validation');
  });

  it.each(['en', 'zh-CN'])('labels first-context sources without exposing plugin identifiers in %s', async language => {
    const i18n = createInstance();
    await i18n.init({ lng: language, defaultNS: 'app', resources: { en: { app: en }, 'zh-CN': { app: zh } } });
    const label = (source: string) => getMemorySourceLabel(i18n.t.bind(i18n), source);
    for (const source of [
      'safari_history', 'edge_history', 'firefox_history', 'github_activity', 'photo_library_directory',
      'local_documents', 'local_documents_search', 'obsidian_vault', 'obsidian_vault_search',
    ]) {
      expect(label(source), source).not.toContain('_');
    }
    expect(label('safari_history')).toContain('Safari');
    expect(label('firefox_history')).toContain('Firefox');
    expect(label('github_activity')).toContain('GitHub');
    expect(label('local_documents_search')).toContain(language === 'en' ? 'search only' : '仅检索');
  });
});
