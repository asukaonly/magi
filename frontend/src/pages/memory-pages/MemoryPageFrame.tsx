import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';

export {
  MEMORY_GHOST_ACTION_CLASS,
  MEMORY_PRIMARY_ACTION_CLASS,
} from '@/components/memory/memoryActionStyles';

interface MemoryPageFrameProps {
  title: string;
  description: string;
  filters?: ReactNode;
  actions?: ReactNode;
  headerMeta?: ReactNode;
  subToolbar?: ReactNode;
  toolbarClassName?: string;
  children: ReactNode;
  className?: string;
  contentClassName?: string;
  hideHeader?: boolean;
  scrollable?: boolean;
}

export const MemoryPageFrame = ({
  title,
  description,
  filters,
  actions,
  headerMeta,
  subToolbar,
  toolbarClassName,
  children,
  className,
  contentClassName,
  hideHeader = false,
  scrollable = true,
}: MemoryPageFrameProps) => (
  <div
    data-testid="memory-theme-root"
    className={cn(
      'memory-theme-surface flex h-full w-full flex-col',
      scrollable ? 'overflow-y-auto' : 'overflow-hidden',
    )}
  >
    {subToolbar ? (
      <div
        data-testid="memory-sub-toolbar"
        className="sticky top-0 z-10 shrink-0 bg-[hsl(var(--memory-background)/0.92)] backdrop-blur-xs after:pointer-events-none after:absolute after:inset-x-0 after:bottom-0 after:border-b after:border-[hsl(var(--memory-divider)/0.55)]"
      >
        <div className={cn('mx-auto flex min-h-10 w-full max-w-[960px] flex-wrap items-center justify-between gap-x-4 gap-y-1.5 px-4 py-1', toolbarClassName)}>
          {subToolbar}
        </div>
      </div>
    ) : null}
    <div
      data-testid="memory-page-container"
      className={cn(
        'mx-auto flex w-full max-w-[960px] flex-1 flex-col gap-4 px-4 py-4',
        !scrollable && 'min-h-0',
        className,
      )}
    >
      {!hideHeader ? (
        <section
          data-testid="memory-page-header"
          className="border-b border-[hsl(var(--memory-divider)/0.8)] px-2 pb-4 pt-2"
        >
          <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
            <div className="min-w-0 space-y-1">
              <h1 className="text-[1.35rem] font-semibold tracking-[-0.02em] text-[hsl(var(--memory-title))]">{title}</h1>
              <p className="max-w-3xl text-[13.5px] leading-6 text-[hsl(var(--memory-body))]">{description}</p>
            </div>
            {actions || headerMeta ? (
              <div className="flex flex-col gap-2 lg:min-w-fit lg:self-stretch lg:items-end lg:justify-between">
                {actions ? <div className="flex flex-wrap items-center gap-2 lg:justify-end">{actions}</div> : null}
                {headerMeta ? <div className="max-w-full">{headerMeta}</div> : null}
              </div>
            ) : null}
          </div>

          {filters ? (
            <div
              data-testid="memory-page-filters"
              className="mt-4"
            >
              {filters}
            </div>
          ) : null}
        </section>
      ) : null}

      <div className={cn('pb-5', contentClassName)}>{children}</div>
    </div>
  </div>
);

export const memoryToolbarItemClass = (selected: boolean) => cn(
  'inline-flex h-7 items-center gap-1.5 whitespace-nowrap rounded-md px-2.5 text-[13px] transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-[hsl(var(--memory-accent)/0.24)]',
  selected
    ? 'bg-[hsl(var(--memory-accent-soft)/0.62)] font-medium text-[hsl(var(--memory-title))]'
    : 'font-normal text-[hsl(var(--memory-muted))] hover:bg-[hsl(var(--memory-panel-subtle)/0.65)] hover:text-[hsl(var(--memory-title))]',
);

export const MemoryHeroStat = ({
  label,
  value,
  tone = 'default',
}: {
  label: string;
  value: ReactNode;
  tone?: 'default' | 'accent';
}) => (
  <div
    className={cn(
      'rounded-xl border px-4 py-3',
      tone === 'accent'
        ? 'border-[hsl(var(--memory-accent)/0.2)] bg-[hsl(var(--memory-accent-soft)/0.45)]'
        : 'border-[hsl(var(--memory-border)/0.6)] bg-[hsl(var(--memory-panel))]'
    )}
  >
    <div className="text-xs text-[hsl(var(--memory-muted))]">{label}</div>
    <div className="mt-1 text-lg font-semibold tabular-nums text-[hsl(var(--memory-title))]">{value}</div>
  </div>
);

export const MemoryWorkspacePanel = ({
  title,
  description,
  children,
  className,
  testId,
}: {
  title: string;
  description?: string;
  children: ReactNode;
  className?: string;
  testId?: string;
}) => (
  <section
    data-testid={testId}
    className={cn(
      'rounded-xl border border-[hsl(var(--memory-border)/0.65)] bg-[hsl(var(--memory-panel))] px-5 py-5 shadow-[0_1px_3px_hsl(var(--memory-shadow)/0.025)] sm:px-6',
      className
    )}
  >
    <div className="space-y-1">
      <h2 className="text-base font-semibold tracking-[-0.01em] text-[hsl(var(--memory-title))]">{title}</h2>
      {description ? <p className="text-[13.5px] leading-6 text-[hsl(var(--memory-body))]">{description}</p> : null}
    </div>
    <div className={cn(description ? 'mt-4' : 'mt-3.5')}>{children}</div>
  </section>
);

export const MemoryTag = ({ children }: { children: ReactNode }) => (
  <span className="inline-flex items-center rounded-md border border-[hsl(var(--memory-tag-border)/0.6)] bg-[hsl(var(--memory-tag-bg))] px-2 py-0.5 text-xs text-[hsl(var(--memory-body))]">
    {children}
  </span>
);

export const MEMORY_FILTER_INPUT_CLASS =
  'h-9 rounded-lg border border-[hsl(var(--memory-input-border)/0.7)] bg-[hsl(var(--memory-input-bg))] px-3 text-sm text-[hsl(var(--memory-title))] placeholder:text-[hsl(var(--memory-input-placeholder))] placeholder:text-sm transition-colors hover:border-[hsl(var(--memory-input-border))] focus-visible:ring-2 focus-visible:ring-[hsl(var(--memory-accent)/0.16)] focus-visible:ring-offset-0';

export const MEMORY_FILTER_SELECT_CLASS =
  'flex h-9 w-full rounded-lg border border-[hsl(var(--memory-input-border)/0.7)] bg-[hsl(var(--memory-input-bg))] px-3 py-2 text-sm text-[hsl(var(--memory-title))] outline-hidden transition-colors hover:border-[hsl(var(--memory-input-border))] focus:ring-2 focus:ring-[hsl(var(--memory-accent)/0.16)]';

export const MEMORY_ACTION_BUTTON_CLASS =
  'h-9 rounded-lg border border-[hsl(var(--memory-border)/0.65)] bg-[hsl(var(--memory-panel))] px-3.5 text-sm font-medium text-[hsl(var(--memory-title))] transition-colors hover:bg-[hsl(var(--memory-panel-subtle))]';

export const MEMORY_INFO_PANEL_CLASS =
  'rounded-xl border border-[hsl(var(--memory-border)/0.55)] bg-[hsl(var(--memory-panel-subtle)/0.45)] px-4 py-3.5 text-sm leading-6 text-[hsl(var(--memory-body))]';

export const MEMORY_EMPTY_PANEL_CLASS =
  'rounded-xl border border-dashed border-[hsl(var(--memory-empty-border)/0.65)] bg-[hsl(var(--memory-empty-bg)/0.45)] px-5 py-4 text-sm leading-6 text-[hsl(var(--memory-muted))]';

export const MEMORY_SECTION_CARD_CLASS =
  'rounded-xl border border-[hsl(var(--memory-border)/0.65)] bg-[hsl(var(--memory-panel))] p-5 shadow-[0_1px_3px_hsl(var(--memory-shadow)/0.025)]';

export const MEMORY_SECTION_SURFACE_CLASS =
  'rounded-xl border border-[hsl(var(--memory-border)/0.65)] bg-[hsl(var(--memory-panel))] px-5 py-5 shadow-[0_1px_3px_hsl(var(--memory-shadow)/0.025)] sm:px-6';

export const MEMORY_INTERACTIVE_CARD_CLASS =
  'group flex items-center justify-between rounded-xl border border-[hsl(var(--memory-border)/0.65)] bg-[hsl(var(--memory-panel))] px-5 py-4 shadow-[0_1px_3px_hsl(var(--memory-shadow)/0.025)] transition-colors duration-150 hover:border-[hsl(var(--memory-border))] hover:bg-[hsl(var(--memory-panel-elevated))]';

export default MemoryPageFrame;
