import { type ReactNode } from 'react';
import { Loader2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import {
  MEMORY_GHOST_ACTION_CLASS,
  MEMORY_PRIMARY_ACTION_CLASS,
} from '@/components/memory/memoryActionStyles';

const TONE_DOT_CLASS: Record<'amber' | 'green' | 'blue', string> = {
  amber: 'bg-amber-500/80 dark:bg-amber-400/80',
  green: 'bg-emerald-500/80 dark:bg-emerald-400/80',
  blue: 'bg-sky-500/80 dark:bg-sky-400/80',
};

export function PendingSection({
  title,
  description,
  count,
  tone,
  hideHeader,
  children,
}: {
  title: string;
  description: string;
  count: number;
  hideHeader: boolean;
  tone: 'amber' | 'green' | 'blue';
  children: ReactNode;
}) {
  if (count === 0) {
    return null;
  }
  return (
    <section aria-label={title}>
      {!hideHeader ? (
        <header className="mb-2.5 flex items-baseline justify-between gap-4">
          <div className="min-w-0">
            <h2 className="flex items-center gap-2 text-[13px] font-semibold text-[hsl(var(--memory-title))]">
              <span aria-hidden="true" className={cn('h-1.5 w-1.5 shrink-0 rounded-full', TONE_DOT_CLASS[tone])} />
              {title}
            </h2>
            <p className="mt-0.5 text-xs leading-5 text-[hsl(var(--memory-muted))]">{description}</p>
          </div>
          <span className="shrink-0 text-xs tabular-nums text-[hsl(var(--memory-muted))]">{count}</span>
        </header>
      ) : null}
      <div className="divide-y divide-[hsl(var(--memory-divider)/0.55)] overflow-hidden rounded-xl border border-[hsl(var(--memory-border)/0.65)] bg-[hsl(var(--memory-panel))] shadow-[0_1px_3px_hsl(var(--memory-shadow)/0.025)]">{children}</div>
    </section>
  );
}

export function PendingCard({
  testId,
  label,
  title,
  body,
  meta,
  selection,
  actions,
}: {
  testId: string;
  label?: string;
  title: string;
  body: string;
  meta: string;
  selection?: ReactNode;
  actions: ReactNode;
}) {
  return (
    <article
      data-testid={testId}
      className={cn(
        'grid gap-2.5 px-4 py-3.5 transition-colors hover:bg-[hsl(var(--memory-panel-subtle)/0.32)] md:items-center md:gap-6',
        selection
          ? 'grid-cols-[auto_minmax(0,1fr)] md:grid-cols-[auto_minmax(0,1fr)_auto]'
          : 'md:grid-cols-[minmax(0,1fr)_auto]',
      )}
    >
      {selection ? <div className="pt-1 md:self-start md:pt-1.5">{selection}</div> : null}
      <div className="min-w-0">
        {(label || meta) ? (
          <div className="mb-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-[hsl(var(--memory-muted))]">
            {label ? <span>{label}</span> : null}
            {label && meta ? <span aria-hidden="true">·</span> : null}
            {meta ? <span>{meta}</span> : null}
          </div>
        ) : null}
        <h3 className="wrap-break-word text-[14px] font-medium leading-6 text-[hsl(var(--memory-title))]">{title}</h3>
        {body ? <p className="mt-0.5 line-clamp-2 text-[13px] leading-5 text-[hsl(var(--memory-body))]">{body}</p> : null}
      </div>
      <div className={cn(selection && 'col-start-2 md:col-start-3', 'flex flex-wrap items-center gap-1 md:flex-nowrap md:justify-self-end')}>{actions}</div>
    </article>
  );
}

export function ReviewActions({
  busy,
  confirmLabel,
  rejectLabel,
  onConfirm,
  onReject,
}: {
  busy: boolean;
  confirmLabel: string;
  rejectLabel: string;
  onConfirm: () => void;
  onReject: () => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-1">
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className={MEMORY_PRIMARY_ACTION_CLASS}
        disabled={busy}
        onClick={onConfirm}
      >
        {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
        {confirmLabel}
      </Button>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className={MEMORY_GHOST_ACTION_CLASS}
        disabled={busy}
        onClick={onReject}
      >
        {rejectLabel}
      </Button>
    </div>
  );
}

export function ConflictActions({
  busy,
  onConfirm,
  onReject,
}: {
  busy: boolean;
  onConfirm: () => void;
  onReject: () => void;
}) {
  const { t } = useTranslation('app');
  return (
    <div className="flex flex-wrap items-center gap-1">
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className={MEMORY_PRIMARY_ACTION_CLASS}
        disabled={busy}
        onClick={onConfirm}
      >
        {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
        {t('memory.pending.actions.acceptConflict')}
      </Button>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className={MEMORY_GHOST_ACTION_CLASS}
        disabled={busy}
        onClick={onReject}
      >
        {t('memory.pending.actions.keepExisting')}
      </Button>
    </div>
  );
}
