import type { ReactNode, Ref } from 'react';
import { Ellipsis } from 'lucide-react';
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
    <nav aria-label={label} className="mx-3 mb-3 mt-2 space-y-0.5 border-b border-border/50 pb-3">
      {children}
    </nav>
  );
}

export function SidebarButton({
  label,
  icon,
  active,
  quietActive = false,
  onClick,
  count = 0,
}: {
  label: string;
  icon: ReactNode;
  active: boolean;
  /** Keep a quiet text+icon indicator when a child item in the lower rail holds the selection fill. */
  quietActive?: boolean;
  onClick: () => void;
  count?: number;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      aria-current={active ? 'page' : undefined}
      className={cn(
        'flex h-8.5 w-full items-center gap-2.5 rounded-lg px-2.5 text-left text-[13px] font-medium transition-colors duration-150 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
        active
          ? quietActive
            ? 'font-semibold text-[hsl(var(--sidebar-active-foreground))] hover:bg-[hsl(var(--sidebar-hover)/0.56)]'
            : 'bg-[hsl(var(--sidebar-active)/0.78)] font-semibold text-[hsl(var(--sidebar-active-foreground))]'
          : 'text-[hsl(var(--sidebar-foreground)/0.82)] hover:bg-[hsl(var(--sidebar-hover)/0.56)] hover:text-[hsl(var(--sidebar-active-foreground))] dark:hover:text-foreground',
      )}
    >
      <span
        className={cn(
          'shrink-0',
          active
            ? quietActive
              ? 'text-primary'
              : 'text-[hsl(var(--sidebar-active-foreground))]'
            : 'text-[hsl(var(--sidebar-muted))]',
        )}
      >
        {icon}
      </span>
      <span className="flex-1">{label}</span>
      {count > 0 && <span className="text-xs tabular-nums text-muted-foreground">{Math.min(count, 99)}</span>}
    </button>
  );
}

export function SidebarRail({
  title,
  hideTitle = false,
  testId,
  listRef,
  status,
  children,
}: {
  title: string;
  hideTitle?: boolean;
  testId: string;
  listRef?: Ref<HTMLDivElement>;
  status?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="flex min-h-0 flex-1 flex-col" data-testid={testId}>
      <h2 className={hideTitle ? 'sr-only' : 'mx-3 px-2.5 py-1 text-[11.5px] font-medium text-muted-foreground'}>
        {title}
      </h2>
      <div className="flex min-h-0 flex-1 flex-col px-3 py-0.5">
        {status}
        <div ref={listRef} className="min-h-0 flex-1 overflow-y-auto pr-0.5 scrollbar-thin scrollbar-thumb-border scrollbar-track-transparent">
          {children}
        </div>
      </div>
    </div>
  );
}

export function RecentSessions({ title, hideTitle = false, listRef, status, children }: {
  title: string;
  hideTitle?: boolean;
  listRef?: Ref<HTMLDivElement>;
  status?: ReactNode;
  children: ReactNode;
}) {
  return (
    <SidebarRail title={title} hideTitle={hideTitle} testId="sidebar-conversation-rail" listRef={listRef} status={status}>
      {children}
    </SidebarRail>
  );
}

export function RecentSessionRow({
  active,
  displayLabel,
  timeLabel,
  unreadCount = 0,
  menuOpen = false,
  actionsLabel,
  onSelect,
  onOpenMenu,
}: {
  active: boolean;
  displayLabel: string;
  timeLabel?: string;
  unreadCount?: number;
  menuOpen?: boolean;
  actionsLabel?: string;
  onSelect: () => void;
  onOpenMenu?: (anchor: PointMenuAnchor) => void;
}) {
  const menuTrigger = usePointMenuTrigger(onOpenMenu);
  const tooltip = timeLabel ? `${displayLabel} · ${timeLabel}` : displayLabel;

  return (
    <div
      className={cn(
        'group/session relative flex h-8.5 items-center rounded-lg transition-colors duration-150 ease-out',
        active
          ? 'bg-[hsl(var(--sidebar-active)/0.78)] text-[hsl(var(--sidebar-active-foreground))]'
          : 'text-[hsl(var(--sidebar-foreground)/0.84)] hover:bg-[hsl(var(--sidebar-hover)/0.56)] hover:text-[hsl(var(--sidebar-active-foreground))] dark:hover:text-foreground',
      )}
    >
      <button
        type="button"
        data-recent-session
        onClick={onSelect}
        {...menuTrigger}
        aria-label={displayLabel}
        aria-current={active ? 'page' : undefined}
        className={cn(
          'flex h-full min-w-0 flex-1 items-center gap-2 rounded-lg pl-2.5 text-left text-[13px] transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring',
          onOpenMenu ? 'pr-8' : 'pr-2.5',
        )}
        title={tooltip}
      >
        <span className={cn('min-w-0 flex-1 truncate', active ? 'font-semibold' : 'font-normal')}>
          {displayLabel}
        </span>
      </button>

      {unreadCount > 0 ? (
        <span
          className={cn(
            'pointer-events-none absolute right-2 inline-flex min-w-4.5 items-center justify-center rounded-full bg-[hsl(var(--sidebar-badge))] px-1.5 py-0.5 text-[10px] font-medium text-[hsl(var(--sidebar-badge-foreground))]',
            onOpenMenu && 'group-hover/session:hidden group-focus-within/session:hidden',
            menuOpen && 'hidden',
          )}
        >
          {Math.min(unreadCount, 99)}
        </span>
      ) : null}

      {onOpenMenu ? (
        <button
          type="button"
          aria-label={actionsLabel}
          title={actionsLabel}
          aria-haspopup="menu"
          aria-expanded={menuOpen}
          onClick={(event) => {
            event.stopPropagation();
            const rect = event.currentTarget.getBoundingClientRect();
            onOpenMenu({
              trigger: event.currentTarget,
              x: rect.right,
              y: rect.bottom + 4,
              keyboard: event.detail === 0,
            });
          }}
          className={cn(
            'absolute right-1 flex h-6.5 w-6.5 items-center justify-center rounded-md text-[hsl(var(--sidebar-muted))] transition-opacity duration-150',
            'hover:bg-[hsl(var(--sidebar-hover))] hover:text-[hsl(var(--sidebar-active-foreground))]',
            'focus-visible:opacity-100 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
            menuOpen
              ? 'opacity-100 text-[hsl(var(--sidebar-active-foreground))]'
              : 'opacity-0 group-hover/session:opacity-100 group-focus-within/session:opacity-100',
          )}
        >
          <Ellipsis className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      ) : null}
    </div>
  );
}
