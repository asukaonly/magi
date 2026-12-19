import { cn } from '@/lib/utils';
import { LoadingSpinner } from './loading-spinner';

interface PanelStatusProps {
  message: string;
  loading?: boolean;
  className?: string;
}

export function PanelStatus({ message, loading, className }: PanelStatusProps) {
  return (
    <div role="status" className={cn('flex items-center justify-center gap-2 py-8 text-center text-sm text-muted-foreground', className)}>
      {loading && <LoadingSpinner className="h-4 w-4" />}
      <span>{message}</span>
    </div>
  );
}
