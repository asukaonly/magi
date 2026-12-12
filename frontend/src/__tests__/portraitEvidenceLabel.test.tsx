import { fireEvent, render, screen } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import { createInstance } from 'i18next';
import { I18nextProvider } from 'react-i18next';
import en from '@/i18n/locales/en/app.json';
import zh from '@/i18n/locales/zh-CN/app.json';
import { PortraitEvidenceLabel, portraitItemText } from '@/components/memory/portrait/PortraitEvidenceLabel';
import { buildPortraitViewModel, type PortraitDisplayItem } from '@/components/memory/portrait/portraitGrouping';

const item: PortraitDisplayItem = { id: 'a', text: 'stored text', source: '', sourceKey: null, assertionId: 'a', evidenceBasis: 'inferred', basisCount: 3, expression: { kind: 'behavior', value: 'jazz', horizon: 'recent' } };
describe('portrait evidence wording', () => {
  it('renders inference and source count in the selected language', async () => {
    const i18n = createInstance();
    await i18n.init({ lng: 'en', defaultNS: 'app', resources: { en: { app: en }, 'zh-CN': { app: zh } } });
    const view = render(<I18nextProvider i18n={i18n}><PortraitEvidenceLabel item={item} /></I18nextProvider>);
    expect(screen.getByText('Inferred from activity · 3 source records')).toBeInTheDocument();
    expect(portraitItemText(item, i18n.t.bind(i18n))).toContain('recent activity suggests');
    await i18n.changeLanguage('zh-CN');
    view.rerender(<I18nextProvider i18n={i18n}><PortraitEvidenceLabel item={item} /></I18nextProvider>);
    expect(screen.getByText('根据行为推测 · 3 条来源记录')).toBeInTheDocument();
    expect(portraitItemText(item, i18n.t.bind(i18n))).toContain('根据近期活动推测');
  });
});

it('shows correction provenance, suppresses incomplete summaries and offers separate entry', async () => {
  const i18n = createInstance();
  await i18n.init({ lng: 'zh-CN', defaultNS: 'app', resources: { 'zh-CN': { app: zh } } });
  const base = {
    assertion_id: 'a', id: 'a', text: '用户喜欢陶笛。', source: '', source_key: 'user_correction',
    basis_count: 0, basis_refs: [], evidence_basis: 'user_confirmed' as const, updated_at: 1700000000,
    correction_value_options: ['like', 'dislike'], display_status: 'complete' as const,
  };
  const [corrected, incomplete] = buildPortraitViewModel({
    world: { total_count: 2, groups: [
      { id: 'preferences', summary: 'Previously cached wording', items: [
        base, { ...base, assertion_id: 'b', id: 'b', display_status: 'partial', text: '用户喜欢尚未解析的对象。' },
      ] },
    ] },
    review: { items: [] }, recent: { items: [] },
  }).worldGroups.filter((group) => group.id === 'preferences' && !group.summary)[0].items;
  const onSupplement = vi.fn();
  const view = render(<I18nextProvider i18n={i18n}><PortraitEvidenceLabel item={corrected} /></I18nextProvider>);
  expect(screen.getByText(/来自你的手动修正 · 更新于/)).toBeInTheDocument();
  expect(screen.queryByText(/0 条来源/)).not.toBeInTheDocument();
  view.rerender(<I18nextProvider i18n={i18n}><PortraitEvidenceLabel item={incomplete} onSupplement={onSupplement} /></I18nextProvider>);
  expect(screen.queryByText(/你已确认/)).not.toBeInTheDocument();
  expect(portraitItemText(incomplete, i18n.t.bind(i18n))).toContain('缺少明确对象');
  fireEvent.click(screen.getByRole('button', { name: '另写一条完整记录' }));
  expect(onSupplement).toHaveBeenCalledOnce();
});
