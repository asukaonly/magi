import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';

export function DesktopSurface({ children }: { children: ReactNode }) {
  return (
    <div className="desktop-surface relative grid min-h-0 w-full flex-1 grid-cols-[auto_minmax(0,1fr)] grid-rows-[minmax(0,1fr)] overflow-hidden">
      {children}
    </div>
  );
}

export function WorkspacePanel({ sidebarCollapsed, children }: { sidebarCollapsed: boolean; children: ReactNode }) {
  return (
    <div className={cn(
      'col-start-2 mb-2 mr-2 flex min-h-0 min-w-0 overflow-hidden rounded-xl border border-[hsl(var(--app-chrome-divider)/0.85)] bg-[hsl(var(--chat-surface))] shadow-[0_1px_4px_hsl(var(--shadow-color)/0.04)] dark:shadow-[0_1px_6px_hsl(var(--shadow-color)/0.28)]',
      sidebarCollapsed && 'ml-2',
    )}>
      {children}
    </div>
  );
}
