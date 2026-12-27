import type { ReactNode, Ref } from 'react';
import { cn } from '@/lib/utils';

export interface MemoryPageSurfaceProps {
  subToolbar?: ReactNode;
  toolbarClassName?: string;
  children: ReactNode;
  className?: string;
  scrollable?: boolean;
  viewportRef?: Ref<HTMLDivElement>;
}

export const MemoryPageSurface = ({
  subToolbar, toolbarClassName, children, className, scrollable = true, viewportRef,
}: MemoryPageSurfaceProps) => (
  <div
    ref={viewportRef}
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
      {children}
    </div>
  </div>
);
