import type { CSSProperties, FC, ReactNode } from 'react';
import { cn } from '@/lib/utils';

export const STATISTICS_CHART_TOOLTIP_STYLE: CSSProperties = {
  backgroundColor: 'hsl(var(--card))',
  border: '1px solid hsl(var(--border))',
  borderRadius: '0.5rem',
  boxShadow: '0 4px 12px hsl(var(--shadow-color) / 0.12)',
  color: 'hsl(var(--foreground))',
  fontSize: '12px',
  padding: '8px 10px',
};

export const STATISTICS_CHART_TOOLTIP_LABEL_STYLE: CSSProperties = {
  color: 'hsl(var(--muted-foreground))',
  fontWeight: 500,
  marginBottom: '4px',
};

export const STATISTICS_CHART_TOOLTIP_ITEM_STYLE: CSSProperties = {
  color: 'hsl(var(--foreground))',
  padding: '1px 0',
};

interface StatisticsPageFrameProps {
  toolbar: ReactNode;
  signalRibbon: ReactNode;
  signalColumns?: string;
  mainCanvas: ReactNode;
  summaryRail?: ReactNode;
  secondary?: ReactNode;
  className?: string;
}

export const StatisticsPageFrame: FC<StatisticsPageFrameProps> = ({
  toolbar,
  signalRibbon,
  signalColumns = 'md:grid-cols-4 xl:grid-cols-5',
  mainCanvas,
  summaryRail,
  secondary,
  className,
}) => (
  <div className={cn('flex h-full min-h-0 flex-col gap-6', className)}>
    <div
      data-testid="statistics-page-toolbar"
      className="flex flex-wrap items-center justify-between gap-3 border-b border-[hsl(var(--settings-subnav-border)/0.72)] pb-4"
    >
      {toolbar}
    </div>

    <div
      data-testid="statistics-page-signal-ribbon"
      className={cn('grid gap-4 border-b border-[hsl(var(--settings-subnav-border)/0.56)] pb-4', signalColumns)}
    >
      {signalRibbon}
    </div>

    <div className={cn('grid min-h-0 flex-1 gap-8', summaryRail ? 'xl:grid-cols-[minmax(0,1.5fr)_300px]' : 'grid-cols-1')}>
      <div className="min-h-0 space-y-6">
        <div data-testid="statistics-page-main-canvas">{mainCanvas}</div>
        {secondary ? <div>{secondary}</div> : null}
      </div>
      {summaryRail ? (
        <aside data-testid="statistics-page-summary-rail" className="space-y-4 xl:border-l xl:border-[hsl(var(--settings-subnav-border)/0.56)] xl:pl-6">
          {summaryRail}
        </aside>
      ) : null}
    </div>
  </div>
);

export default StatisticsPageFrame;
