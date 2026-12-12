import { useTranslation } from 'react-i18next';
import { ChevronDown, History } from 'lucide-react';
import { PortraitEvidenceLabel, portraitItemText } from './PortraitEvidenceLabel';
import { PORTRAIT_STARTERS } from './portraitStarterPrompts';
import { Button } from '@/components/ui/button';
import type { PortraitDisplayItem, PortraitWorldGroup } from './portraitGrouping';

interface PortraitWorldMapProps {
  groups: PortraitWorldGroup[];
  totalCount: number;
  onCorrect: (item: PortraitDisplayItem) => void;
  onViewHistory?: (item: PortraitDisplayItem) => void;
  onChanged?: () => void;
  onSelectStarterPrompt?: (text: string) => void;
  onSupplement?: () => void;
}

export const PortraitWorldMap = ({ groups, totalCount, onCorrect, onViewHistory, onChanged, onSelectStarterPrompt, onSupplement }: PortraitWorldMapProps) => {
  const { t } = useTranslation('app');
  const visibleGroups = groups.filter((group) => group.summary || group.items.length > 0);

  return (
    <section data-testid="portrait-world-map">
      <header className="flex items-baseline justify-between gap-4">
        <h2 className="text-[13px] font-semibold text-[hsl(var(--memory-title))]">
          {t('memory.portrait.world.summaryTitle')}
        </h2>
        {visibleGroups.length === 0 ? (
          <p className="text-xs text-[hsl(var(--memory-muted))]">{t('memory.portrait.world.growingMeta')}</p>
        ) : totalCount > 0 ? (
          <p className="text-xs tabular-nums text-[hsl(var(--memory-muted))]">
            {t('memory.portrait.world.meta', { count: totalCount })}
          </p>
        ) : null}
      </header>
      {visibleGroups.length === 0 ? (
        <div className="mt-4 grid gap-3 sm:grid-cols-3">
          {PORTRAIT_STARTERS.map(({ group, prompt }) => (
            <button
              key={group}
              type="button"
              data-testid="portrait-world-preview"
              onClick={() => onSelectStarterPrompt?.(t(`memory.portrait.addFact.prompts.${prompt}`))}
              className="rounded-xl border border-dashed border-[hsl(var(--memory-border)/0.72)] bg-[hsl(var(--memory-panel-subtle)/0.28)] px-4 py-3.5 text-left transition-colors hover:border-[hsl(var(--memory-border))] hover:bg-[hsl(var(--memory-panel-subtle)/0.52)] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
            >
              <span className="block text-sm font-medium text-[hsl(var(--memory-title))]">{t(`memory.portrait.world.groups.${group}`)}</span>
              <span className="mt-1 block text-xs leading-5 text-[hsl(var(--memory-muted))]">{t(`memory.portrait.world.preview.${prompt}`)}</span>
            </button>
          ))}
        </div>
      ) : (
        <div className="mt-4 grid gap-4 md:grid-cols-2" data-testid="portrait-world-groups">
          {visibleGroups.map((group) => {
            const detailItems = group.summary ? group.items : group.items.slice(4);
            return (
              <article
                key={group.id}
                data-testid={`portrait-world-branch-${group.id}`}
                className="min-w-0 rounded-xl border border-[hsl(var(--memory-border)/0.55)] bg-[hsl(var(--memory-panel))] px-5 py-4"
              >
                <h3 className="text-xs font-semibold text-[hsl(var(--memory-muted))]">
                  {t(`memory.portrait.world.groups.${group.id}`)}
                </h3>
                <div className="mt-3 space-y-3">
                  {group.summary ? (
                    <p className="text-[1.05rem] font-medium leading-8 text-[hsl(var(--memory-title))]">
                      {group.summary}
                    </p>
                  ) : (
                    group.items.slice(0, 4).map((item) => (
                      <div key={item.id} className="group flex items-start justify-between gap-3">
                        <p className="min-w-0 flex-1 text-[0.95rem] leading-7 text-[hsl(var(--memory-title))]">{portraitItemText(item, t)}<PortraitEvidenceLabel item={item} onChanged={onChanged} onSupplement={onSupplement} /></p>
                        {item.assertionId && item.correctionValue != null ? (
                          <div className="flex shrink-0 items-center gap-1 opacity-0 transition-opacity focus-within:opacity-100 group-hover:opacity-100">
                            {onViewHistory ? (
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                className="min-h-9 shrink-0 rounded-lg px-2 text-[hsl(var(--memory-muted))] hover:bg-[hsl(var(--memory-panel-subtle)/0.72)] hover:text-[hsl(var(--memory-title))]"
                                onClick={() => onViewHistory(item)}
                                aria-label={t('memory.portrait.world.historyItem', { defaultValue: '查看 {{value}} 的修正记录', value: portraitItemText(item, t) })}
                              >
                                <History className="mr-1 h-3.5 w-3.5" aria-hidden="true" />
                                {t('memory.portrait.world.history', { defaultValue: '记录' })}
                              </Button>
                            ) : null}
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              className="min-h-9 shrink-0 rounded-lg px-2.5 text-[hsl(var(--memory-body))] hover:bg-[hsl(var(--memory-panel-subtle)/0.72)] hover:text-[hsl(var(--memory-title))]"
                              onClick={() => onCorrect(item)}
                              aria-label={t('memory.portrait.world.correctItem', { defaultValue: '修正 {{value}}', value: portraitItemText(item, t) })}
                            >
                              {t('memory.portrait.world.correct', { defaultValue: '修正' })}
                            </Button>
                          </div>
                        ) : null}
                      </div>
                    ))
                  )}
                  {detailItems.length > 0 ? (
                    <details className="group/details pt-1">
                      <summary className="flex min-h-9 cursor-pointer list-none items-center gap-1.5 text-xs font-medium text-[hsl(var(--memory-muted))] outline-hidden transition-colors duration-200 hover:text-[hsl(var(--memory-title))] focus-visible:ring-2 focus-visible:ring-[hsl(var(--memory-accent)/0.14)]">
                        {t('memory.portrait.world.inspectItems', {
                          defaultValue: '查看 {{count}} 条具体信息',
                          count: detailItems.length,
                        })}
                        <ChevronDown className="h-3.5 w-3.5 transition-transform group-open/details:rotate-180" aria-hidden="true" />
                      </summary>
                      <div className="mt-2 space-y-2">
                        {detailItems.map((item) => (
                          <div key={item.id} className="group flex items-start justify-between gap-3 rounded-lg bg-[hsl(var(--memory-panel-subtle)/0.32)] px-3 py-2.5">
                            <p className="min-w-0 flex-1 text-sm leading-6 text-[hsl(var(--memory-title))]">{portraitItemText(item, t)}<PortraitEvidenceLabel item={item} onChanged={onChanged} onSupplement={onSupplement} /></p>
                            {item.assertionId && item.correctionValue != null ? (
                              <div className="flex shrink-0 items-center gap-1 opacity-0 transition-opacity focus-within:opacity-100 group-hover:opacity-100">
                                {onViewHistory ? (
                                  <Button
                                    type="button"
                                    variant="ghost"
                                    size="sm"
                                    className="min-h-9 shrink-0 rounded-lg px-2 text-[hsl(var(--memory-muted))] hover:bg-[hsl(var(--memory-panel-subtle)/0.72)] hover:text-[hsl(var(--memory-title))]"
                                    onClick={() => onViewHistory(item)}
                                    aria-label={t('memory.portrait.world.historyItem', { defaultValue: '查看 {{value}} 的修正记录', value: portraitItemText(item, t) })}
                                  >
                                    <History className="mr-1 h-3.5 w-3.5" aria-hidden="true" />
                                    {t('memory.portrait.world.history', { defaultValue: '记录' })}
                                  </Button>
                                ) : null}
                                <Button
                                  type="button"
                                  variant="ghost"
                                  size="sm"
                                  className="min-h-9 shrink-0 rounded-lg px-2.5 text-[hsl(var(--memory-body))] hover:bg-[hsl(var(--memory-panel-subtle)/0.72)] hover:text-[hsl(var(--memory-title))]"
                                  onClick={() => onCorrect(item)}
                                  aria-label={t('memory.portrait.world.correctItem', { defaultValue: '修正 {{value}}', value: portraitItemText(item, t) })}
                                >
                                  {t('memory.portrait.world.correct', { defaultValue: '修正' })}
                                </Button>
                              </div>
                            ) : null}
                          </div>
                        ))}
                      </div>
                    </details>
                  ) : null}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
};

export default PortraitWorldMap;
