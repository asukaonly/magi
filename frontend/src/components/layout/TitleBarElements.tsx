import type { ReactNode } from 'react';
import { PanelLeft } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/utils';

export function titleBarSelectionClass(active: boolean) {
  return cn(
    'focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring',
    active
      ? 'bg-[hsl(var(--sidebar-active)/0.68)] text-[hsl(var(--sidebar-active-foreground))]'
      : 'text-muted-foreground hover:bg-[hsl(var(--sidebar-hover)/0.62)] hover:text-foreground',
  );
}

export function moduleLinkClass(active: boolean) {
  return cn('flex h-7 shrink-0 items-center gap-1.5 rounded-md px-2.5 text-[13px] font-medium',
    titleBarSelectionClass(active));
}

export function ModuleCount({ count }: { count: number }) {
  return count > 0 ? <span className="text-xs tabular-nums text-primary">{Math.min(count, 99)}</span> : null;
}

export function ModuleTabs({ label, children }: { label: string; children: ReactNode }) {
  return (
    <nav aria-label={label} className="mx-auto flex min-w-0 items-center gap-0.5 overflow-x-auto px-1">
      {children}
    </nav>
  );
}

export function SidebarToggle({ collapsed, onToggle }: { collapsed: boolean; onToggle: () => void }) {
  const { t } = useTranslation('app');
  const label = t(collapsed ? 'shell.showSidebar' : 'shell.hideSidebar');
  return (
    <button type="button" onClick={onToggle} aria-expanded={!collapsed}
      aria-label={label} title={label}
      className="flex h-7 w-8 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-[hsl(var(--sidebar-hover)/0.62)] hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
      <PanelLeft size={16} />
    </button>
  );
}
