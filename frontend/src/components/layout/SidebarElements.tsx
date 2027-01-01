import type { ReactNode, Ref } from 'react';
import { usePointMenuTrigger, type PointMenuAnchor } from '@/components/ui/point-menu';
import { cn } from '@/lib/utils';

export function SidebarColumn({ id, children }: { id?: string; children: ReactNode }) {
  return (
    <aside id={id} className="relative flex h-full min-h-0 w-[232px] flex-col overflow-hidden bg-[hsl(var(--app-chrome-surface))] pb-2">
      {children}
    </aside>
  );
}

export function SidebarIdentity({ avatar, name, subtitle }: {
  avatar: ReactNode;
  name: string;
  subtitle: string;
}) {
  return <>
    {avatar}
    <div className="min-w-0 flex-1">
      <div className="truncate text-[13.5px] font-semibold tracking-tight text-[hsl(var(--sidebar-active-foreground))]">
        {name}
      </div>
      <div className="truncate text-[11.5px] leading-4 text-[hsl(var(--sidebar-muted))]">
        {subtitle}
      </div>
    </div>
  </>;
}

export function SidebarHeader({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <div className="flex items-center gap-3 px-3.5 pb-2 pt-2.5" data-testid="sidebar-persona-header" title={title}>
      {children}
    </div>
  );
}

export function SidebarNavigation({ label, children }: { label?: string; children: ReactNode }) {
  return (
    <nav aria-label={label} className="mx-3 mb-4 mt-2 space-y-0.5 border-b border-border/50 pb-3">
      {children}
    </nav>
  );
}

export function SidebarButton({ label, icon, active, onClick, count = 0 }: {
  label: string;
  icon: ReactNode;
  active: boolean;
  onClick: () => void;
  count?: number;
}) {
  return (
    <button type="button" onClick={onClick} aria-label={label} aria-current={active ? 'page' : undefined}
      className={cn(
        'flex h-8.5 w-full items-center gap-2.5 rounded-lg px-2.5 text-left text-[13px] font-medium transition-colors duration-150 focus-visible:ring-2 focus-visible:ring-ring',
        active
          ? 'bg-[hsl(var(--sidebar-active)/0.68)] font-semibold text-[hsl(var(--sidebar-active-foreground))] dark:bg-[hsl(var(--sidebar-active)/0.74)] dark:font-semibold dark:hover:bg-[hsl(var(--sidebar-active))]'
          : 'text-[hsl(var(--sidebar-foreground)/0.82)] hover:bg-[hsl(var(--sidebar-hover)/0.56)] hover:text-[hsl(var(--sidebar-active-foreground))] dark:hover:text-foreground',
      )}>
      <span className={cn('shrink-0', active ? 'text-[hsl(var(--sidebar-active-foreground))]' : 'text-[hsl(var(--sidebar-muted))]')}>{icon}</span>
      <span className="flex-1">{label}</span>
      {count > 0 && <span className="text-xs tabular-nums text-muted-foreground">{Math.min(count, 99)}</span>}
    </button>
  );
}

export function RecentSessions({ title, listRef, status, children }: {
  title: string;
  listRef?: Ref<HTMLDivElement>;
  status?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="flex min-h-0 flex-1 flex-col" data-testid="sidebar-conversation-rail">
      <h2 className="mx-3 px-2 py-1 text-xs font-medium text-muted-foreground">{title}</h2>
      <div className="flex min-h-0 flex-1 flex-col px-3 py-1">
        {status}
        <div ref={listRef} className="min-h-0 flex-1 overflow-y-auto pr-1 scrollbar-thin scrollbar-thumb-border scrollbar-track-transparent">
          {children}
        </div>
      </div>
    </div>
  );
}

export function RecentSessionRow({
  active, displayLabel, timeLabel, unreadCount = 0, onSelect, onOpenMenu,
}: {
  active: boolean;
  displayLabel: string;
  timeLabel?: string;
  unreadCount?: number;
  onSelect: () => void;
  onOpenMenu?: (anchor: PointMenuAnchor) => void;
}) {
  const menuTrigger = usePointMenuTrigger(onOpenMenu);
  return (
    <div
      className={cn(
        'group/session relative flex h-9 items-center rounded-lg transition-colors duration-150 ease-out',
        active
          ? 'bg-[hsl(var(--sidebar-subactive))] text-[hsl(var(--sidebar-active-foreground))] shadow-[0_1px_2px_hsl(var(--shadow-color)/0.06)] ring-1 ring-[hsl(var(--sidebar-border)/0.75)] dark:bg-[hsl(var(--sidebar-subactive)/0.88)] dark:text-foreground dark:shadow-none dark:ring-[hsl(var(--border)/0.6)]'
          : 'text-[hsl(var(--sidebar-foreground)/0.84)] hover:bg-[hsl(var(--sidebar-hover)/0.52)] hover:text-[hsl(var(--sidebar-active-foreground))] dark:hover:text-foreground'
      )}
    >
      <button
        type="button"
        data-recent-session
        onClick={onSelect}
        {...menuTrigger}
        aria-label={displayLabel}
        aria-current={active ? 'page' : undefined}
        className="flex h-full min-w-0 flex-1 items-center gap-2 rounded-lg px-2.5 text-left text-[13px] transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
        title={displayLabel}
      >
        <span className={cn('min-w-0 flex-1 truncate', active ? 'font-semibold' : 'font-normal')}>
          {displayLabel}
        </span>
        {unreadCount > 0 ? (
          <span className="inline-flex min-w-5 items-center justify-center rounded-full bg-[hsl(var(--sidebar-badge))] px-1.5 py-0.5 text-[10px] font-medium text-[hsl(var(--sidebar-badge-foreground))]">
            {Math.min(unreadCount, 99)}
          </span>
        ) : null}
        {timeLabel !== undefined && <span className="shrink-0 text-[11px] tabular-nums text-[hsl(var(--sidebar-muted))] opacity-0 transition-opacity duration-150 group-hover/session:opacity-100 group-focus-within/session:opacity-100">
          {timeLabel}
        </span>}
      </button>
    </div>
  );
}
