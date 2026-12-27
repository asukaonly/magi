import { Children, type ReactElement, type ReactNode } from 'react';
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from '@/components/ui/dialog';

/** Let the rendered buttons determine the size, even when a sibling loses access. */
export function ExperiencePhotoGroup({ children, more }: { children: ReactNode; more?: ReactNode }) {
  if (!more && !Children.count(children)) return null;
  return (
    <div className="space-y-1">
      <div className="flex max-w-full items-start gap-2 py-1 empty:hidden [&>button]:min-w-0 [&>button]:max-w-[208px] [&>button:only-child]:max-w-[240px] [&>button:only-child_img]:max-h-[180px]">
        {children}
      </div>
      {more}
    </div>
  );
}

interface PhotoViewerProps {
  title: ReactNode;
  description?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  trigger?: ReactElement;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}

export function ExperiencePhotoViewer({ title, description, meta, actions, children, trigger, open, onOpenChange }: PhotoViewerProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {trigger && <DialogTrigger asChild>{trigger}</DialogTrigger>}
      <DialogContent className="max-h-[95dvh] max-w-4xl overflow-auto p-3"
        {...(!description && { 'aria-describedby': undefined })}>
        <div className="flex min-h-10 flex-wrap items-center gap-x-3 gap-y-1 pb-2 pl-2 pr-12">
          <DialogTitle className="text-sm">{title}</DialogTitle>
          {description && <DialogDescription className="text-xs">{description}</DialogDescription>}
        </div>
        {children}
        {(meta || actions) && (
          <div className="flex flex-wrap items-center justify-between gap-2 px-2 pt-3">
            {meta && <div className="text-sm wrap-anywhere text-muted-foreground">{meta}</div>}
            {actions}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
