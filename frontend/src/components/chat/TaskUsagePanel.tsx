import { ChevronRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { TaskUsage } from '@/api';

export function TaskUsagePanel({ usage }: { usage: TaskUsage }) {
  const { t, i18n } = useTranslation('app');
  const number = new Intl.NumberFormat(i18n.language);
  const price = new Intl.NumberFormat(i18n.language, { maximumSignificantDigits: 8 });
  const unknown = t('chat.trace.taskUsage.unknown');
  const totals = [
    [t('chat.trace.taskUsage.decisions'), number.format(usage.observed_decisions)],
    [t('chat.trace.taskUsage.retries'), number.format(usage.retries)],
    [t('chat.trace.taskUsage.auxiliary'), number.format(usage.auxiliary)],
    [t('chat.trace.taskUsage.tokens'), usage.unmetered === usage.dispatches ? unknown : number.format(usage.known_tokens)],
    [t('chat.trace.taskUsage.unmetered'), number.format(usage.unmetered)],
    [t('chat.trace.taskUsage.unpriced'), number.format(usage.unpriced)],
  ];
  const requests = (value: number) => t('chat.trace.taskUsage.requests', { value: number.format(value) });
  return (
    <details className="group/usage mb-4 rounded-xl border border-border/50 bg-card text-sm tabular-nums shadow-xs">
      <summary className="flex cursor-pointer list-none flex-wrap items-center gap-2 rounded-xl px-4 py-3 hover:bg-muted/20 focus-visible:ring-2 focus-visible:ring-ring">
        <span className="font-semibold">{t('chat.trace.taskUsage.title')}</span>
        <span className="ml-auto text-xs text-muted-foreground">{requests(usage.dispatches)}</span>
        <ChevronRight size={16} className="group-open/usage:rotate-90" />
      </summary>
      <div className="space-y-3 border-t border-border/40 px-4 py-3">
        <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
          {totals.map(([label, value]) => (
            <div key={label}>
              <dt className="text-xs text-muted-foreground">{label}</dt>
              <dd className="font-medium">{value}</dd>
            </div>
          ))}
          <div className="col-span-full">
            <dt className="text-xs text-muted-foreground">{t('chat.trace.taskUsage.estimated')}</dt>
            <dd className="flex flex-wrap gap-x-3 font-medium">
              {usage.cost_by_currency.length === 0 ? unknown : usage.cost_by_currency.map(({ currency, amount }) => (
                <span key={currency}>{currency} {price.format(amount)}</span>
              ))}
            </dd>
          </div>
        </dl>
        <p className="text-xs leading-5 text-muted-foreground">{t('chat.trace.taskUsage.scope')}</p>
        <ul className="divide-y divide-border/40 border-t border-border/40 text-xs leading-5">
          {usage.groups.map((group) => (
            <li
              className="flex flex-wrap items-baseline justify-between gap-x-3 py-2 last:pb-0"
              key={JSON.stringify([group.branch, group.request_kind, group.provider, group.model, group.cost_currency])}
            >
              <div className="min-w-0 wrap-anywhere">
                <span className="font-medium">{group.provider} / {group.model}</span>
                <div className="text-muted-foreground">
                  {t('chat.trace.taskUsage.branch', { value: group.branch })} · {group.request_kind}
                </div>
              </div>
              <div className="flex flex-wrap gap-x-2">
                <span>{requests(group.dispatches)}</span>
                <span>{group.dispatches === group.unmetered
                  ? t('chat.trace.taskUsage.unknownTokens')
                  : t('chat.trace.taskUsage.groupTokens', { value: number.format(group.known_tokens) })}</span>
                <span>{group.known_cost === null
                  ? t('chat.trace.taskUsage.unpriced')
                  : <>{group.cost_currency} {price.format(group.known_cost)}</>}</span>
              </div>
            </li>
          ))}
        </ul>
      </div>
    </details>
  );
}
