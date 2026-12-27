import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';

export function PortraitHeading({ name, meta }: { name: string; meta?: string | null }) {
  return (
    <header data-testid="portrait-hero">
      <h1 className="font-editorial text-[1.75rem] font-semibold tracking-[-0.03em] text-[hsl(var(--memory-title))]">
        {name}
      </h1>
      {meta ? (
        <p className="mt-2 text-[13px] text-[hsl(var(--memory-muted))]">{meta}</p>
      ) : null}
    </header>
  );
}

export function PortraitSection({ totalCount, empty, children }: {
  totalCount: number;
  empty: boolean;
  children: ReactNode;
}) {
  const { t } = useTranslation('app');
  return (
    <section data-testid="portrait-world-map">
      <header className="flex items-baseline justify-between gap-4">
        <h2 className="text-[13px] font-semibold text-[hsl(var(--memory-title))]">
          {t('memory.portrait.world.summaryTitle')}
        </h2>
        {empty ? (
          <p className="text-xs text-[hsl(var(--memory-muted))]">{t('memory.portrait.world.growingMeta')}</p>
        ) : totalCount > 0 ? (
          <p className="text-xs tabular-nums text-[hsl(var(--memory-muted))]">
            {t('memory.portrait.world.meta', { count: totalCount })}
          </p>
        ) : null}
      </header>
      {empty ? children : (
        <div className="mt-4 grid gap-4 md:grid-cols-2" data-testid="portrait-world-groups">
          {children}
        </div>
      )}
    </section>
  );
}

export function PortraitGroupCard({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <article
      data-testid={`portrait-world-branch-${id}`}
      className="min-w-0 rounded-xl border border-[hsl(var(--memory-border)/0.55)] bg-[hsl(var(--memory-panel))] px-5 py-4"
    >
      <h3 className="text-xs font-semibold text-[hsl(var(--memory-muted))]">{title}</h3>
      <div className="mt-3 space-y-3">{children}</div>
    </article>
  );
}
