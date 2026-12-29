import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { createInstance } from 'i18next';
import { I18nextProvider, initReactI18next } from 'react-i18next';
import { describe, expect, it } from 'vitest';

import { parseTraceResponse, type TaskUsage } from '@/api/trace-contract';
import ToolchainDrawer from '@/components/chat/ToolchainDrawer';
import { normalizeTraceSnapshot } from '@/domain/chat/state';
import en from '@/i18n/locales/en/app.json';
import zh from '@/i18n/locales/zh-CN/app.json';
import { chatTrace } from '@/test/trace';

async function traceDrawer(usage: TaskUsage | null) {
  const i18n = createInstance();
  await i18n.use(initReactI18next).init({
    lng: 'zh-CN', fallbackLng: 'en', defaultNS: 'app',
    resources: { en: { app: en }, 'zh-CN': { app: zh } },
  });
  const body = { ...chatTrace(), task_usage: usage };
  const response = parseTraceResponse(body, body.user_id, body.session_id, body.turn_id);
  render(
    <I18nextProvider i18n={i18n}>
      <ToolchainDrawer open onOpenChange={() => {}} loading={false} snapshot={normalizeTraceSnapshot(response)}
        title="Steps" subtitle="Read trace detail" />
    </I18nextProvider>
  );
  return i18n;
}

describe('task accounting in a trace', () => {
  it('separates turn tokens from task totals and shows currencies without adding them', async () => {
    const i18n = await traceDrawer(chatTrace().task_usage);
    expect(screen.getByText('本轮 Token')).toBeVisible();
    expect(screen.getByText('输入 7 / 输出 5')).toBeVisible();
    expect(screen.getByText('已完成')).toBeVisible();
    const heading = screen.getByText('整项任务用量');
    const panel = heading.closest('details');
    if (!panel) throw new Error('Expected a usage disclosure.');
    const summary = within(panel);
    expect(panel).not.toHaveAttribute('open');
    expect(summary.getByText('实际请求 4 次')).toBeVisible();
    fireEvent.click(heading);
    expect(panel).toHaveAttribute('open');
    expect(summary.getByText('决策次数').nextElementSibling).toHaveTextContent('1');
    expect(summary.getByText('重试请求').nextElementSibling).toHaveTextContent('1');
    expect(summary.getByText('辅助请求').nextElementSibling).toHaveTextContent('2');
    expect(summary.getByText('已知 Token').nextElementSibling).toHaveTextContent('15');
    expect(summary.getByText('用量未知').nextElementSibling).toHaveTextContent('2');
    expect(summary.getByText('未计价', { selector: 'dt' }).nextElementSibling).toHaveTextContent('1');
    const amounts = summary.getByText('已知费用估算').nextElementSibling;
    expect(amounts).toHaveTextContent('CNY 0.000004');
    expect(amounts).toHaveTextContent('USD 0.16');
    expect(panel).not.toHaveTextContent('0.160004');
    const groups = summary.getAllByRole('listitem');
    expect(groups).toHaveLength(3);
    expect(groups[0]).toHaveTextContent('分支 1');
    expect(groups[0]).toHaveTextContent('demo / Sol');
    expect(groups[0]).toHaveTextContent('CNY 0.000004');
    expect(groups[1]).toHaveTextContent('分支 2');
    expect(groups[1]).toHaveTextContent('image_generation');
    expect(groups[1]).toHaveTextContent('Token 未知');
    expect(groups[1]).toHaveTextContent('USD 0.16');
    expect(groups[2]).toHaveTextContent('memory:query_expansion');
    expect(groups[2]).toHaveTextContent('未计价');
    await act(() => i18n.changeLanguage('en'));
    expect(summary.getByText('Task usage')).toBeVisible();
    expect(panel).not.toHaveTextContent('未计价');
    expect(groups[1]).toHaveTextContent('Tokens unknown');
    expect(groups[2]).toHaveTextContent('Unpriced');
  });

  it('counts one auxiliary retry once in the dispatch total', async () => {
    const group = { ...chatTrace().task_usage.groups[2], dispatches: 2, retries: 1, auxiliary: 2 };
    await traceDrawer({
      dispatches: 2, observed_decisions: 0, retries: 1, auxiliary: 2, unmetered: 0,
      unpriced: 2, known_tokens: 3, cost_by_currency: [], groups: [group],
    });
    const heading = screen.getByText('整项任务用量');
    expect(heading.parentElement).toHaveTextContent('实际请求 2 次');
    fireEvent.click(heading);
    expect(screen.getByText('重试请求').nextElementSibling).toHaveTextContent('1');
    expect(screen.getByText('辅助请求').nextElementSibling).toHaveTextContent('2');
    expect(screen.getByText('决策次数').nextElementSibling).toHaveTextContent('0');
  });

  it('distinguishes all unknown tokens and charges from measured zeros', async () => {
    const missing = { ...chatTrace().task_usage.groups[2], unmetered: 1, known_tokens: 0 };
    await traceDrawer({
      dispatches: 1, observed_decisions: 0, retries: 0, auxiliary: 1, unmetered: 1,
      unpriced: 1, known_tokens: 0, cost_by_currency: [], groups: [missing],
    });
    fireEvent.click(screen.getByText('整项任务用量'));
    expect(screen.getByText('已知费用估算').nextElementSibling).toHaveTextContent('未知');
    expect(screen.getByText('已知 Token').nextElementSibling).toHaveTextContent('未知');
  });

  it('shows measured zero usage and zero charges', async () => {
    const zero = { ...chatTrace().task_usage.groups[2], known_tokens: 0, cost_currency: 'CNY', known_cost: 0 };
    await traceDrawer({
      dispatches: 1, observed_decisions: 0, retries: 0, auxiliary: 1, unmetered: 0,
      unpriced: 0, known_tokens: 0, cost_by_currency: [{ currency: 'CNY', amount: 0 }], groups: [zero],
    });
    fireEvent.click(screen.getByText('整项任务用量'));
    expect(screen.getByText('已知费用估算').nextElementSibling).toHaveTextContent('CNY 0');
    expect(screen.getByText('已知 Token').nextElementSibling).toHaveTextContent('0');
  });

  it('leaves turn details available without inventing a ledger', async () => {
    await traceDrawer(null);
    expect(screen.getByText('本轮 Token')).toBeVisible();
    expect(screen.queryByText('整项任务用量')).not.toBeInTheDocument();
  });
});
