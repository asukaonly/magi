import type { ChatPortraitObservation } from '@/api/modules/memoryPortrait';
import { cn } from '@/lib/utils';

const dotColors: Record<ChatPortraitObservation['kind'], string> = {
  reflection: 'bg-status-warning/80',
  assertion: 'bg-status-error/80',
  relationship: 'bg-status-info/80',
  procedure: 'bg-status-success/80',
};

export const PortraitCard = ({ observation }: { observation: ChatPortraitObservation }) => {
  return (
    <div
      className="flex flex-col gap-1.5 border-b border-border/40 px-1 py-3 last:border-0 text-[13px] leading-[1.7]"
      data-testid="portrait-card"
    >
      <div className="flex items-start gap-2">
        <span
          className={cn('mt-2 h-1.5 w-1.5 shrink-0 rounded-full', dotColors[observation.kind])}
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1 text-foreground/90">{observation.text}</div>
      </div>
      {observation.basis_summary ? (
        <div className="pl-3.5 text-xs leading-5 text-muted-foreground">
          {observation.basis_summary}
        </div>
      ) : null}
    </div>
  );
};
