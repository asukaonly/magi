import type { ReactElement, ReactNode } from 'react';
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from '@/components/ui/dialog';

export const photoPreviewClass = 'mx-auto max-h-[calc(95dvh-8rem)] max-w-full rounded-lg object-contain';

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

export function PhotoViewer({ title, description, meta, actions, children, trigger, open, onOpenChange }: PhotoViewerProps) {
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
