import { OverlaySurfaceProvider, useOverlaySurface, type OverlaySurface } from './overlay-surface';
import * as React from 'react';
import * as DialogPrimitive from '@radix-ui/react-dialog';
import { X } from 'lucide-react';
import { cn } from '@/lib/utils';
import { useTranslation } from 'react-i18next';

const Dialog = DialogPrimitive.Root;
const DialogTrigger = DialogPrimitive.Trigger;
const DialogPortal = DialogPrimitive.Portal;
const DialogClose = DialogPrimitive.Close;

const DialogOverlay = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Overlay>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Overlay>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Overlay
    ref={ref}
    className={cn(
      'fixed inset-0 z-(--z-dialog) bg-scrim/30 dark:bg-scrim/55 backdrop-blur-[2px] transition-opacity',
      'data-[state=open]:opacity-100 data-[state=closed]:opacity-0',
      className
    )}
    {...props}
  />
));
DialogOverlay.displayName = DialogPrimitive.Overlay.displayName;

const DialogContent = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Content>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Content> & {
    hideClose?: boolean;
    /** Block pointer and keyboard dismissal while a blocking operation is pending. */
    dismissLocked?: boolean;
    disableOutsidePointerEvents?: boolean;
    overlayClassName?: string;
    surface?: OverlaySurface;
    closeLabel?: string;
  }
>(({ className, children, surface, hideClose = false, dismissLocked = false, disableOutsidePointerEvents, overlayClassName, closeLabel, ...props }, ref) => {
  const { t } = useTranslation('app');
  const theme = useOverlaySurface(surface);
  return (
    <DialogPortal>
      <DialogOverlay className={overlayClassName} />
      <DialogPrimitive.Content
        ref={ref}
        {...({ disableOutsidePointerEvents } as Record<string, unknown>)}
        className={cn(
          'fixed left-[50%] top-[50%] z-(--z-dialog) w-[calc(100vw-2rem)] max-w-2xl translate-x-[-50%] translate-y-[-50%]',
          'rounded-2xl border border-border/70 bg-card shadow-xl dark:shadow-[0_24px_64px_-12px_hsl(var(--shadow-color)/0.58)]',
          'data-[state=open]:opacity-100 data-[state=closed]:opacity-0 transition-all',
          theme,
          className
        )}
        {...props}
        onEscapeKeyDown={dismissLocked ? event => event.preventDefault() : props.onEscapeKeyDown}
        onInteractOutside={dismissLocked ? event => event.preventDefault() : props.onInteractOutside}
      >
        <OverlaySurfaceProvider value={theme}>{children}</OverlaySurfaceProvider>
        {!hideClose && !dismissLocked ? (
          <DialogPrimitive.Close
            className="absolute right-3 top-3 flex h-8 w-8 items-center justify-center rounded-lg focus-visible:ring-2 focus-visible:ring-ring text-muted-foreground transition-colors hover:bg-muted hover:text-foreground sm:right-4 sm:top-4"
          >
            <X className="h-4 w-4" />
            <span className="sr-only">{closeLabel ?? t('common.close')}</span>
          </DialogPrimitive.Close>
        ) : null}
      </DialogPrimitive.Content>
    </DialogPortal>
  );
});
DialogContent.displayName = DialogPrimitive.Content.displayName;

const DialogHeader = ({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) => (
  <div className={cn('flex flex-col space-y-1.5 px-6 pb-3 pt-6 text-left', className)} {...props} />
);
DialogHeader.displayName = 'DialogHeader';

const DialogFooter = ({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) => (
  <div className={cn('flex items-center justify-end gap-2 border-t px-6 py-4', className)} {...props} />
);
DialogFooter.displayName = 'DialogFooter';

const DialogTitle = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Title>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Title>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Title ref={ref} className={cn('text-lg font-semibold leading-none', className)} {...props} />
));
DialogTitle.displayName = DialogPrimitive.Title.displayName;

const DialogDescription = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Description>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Description>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Description ref={ref} className={cn('text-sm text-muted-foreground', className)} {...props} />
));
DialogDescription.displayName = DialogPrimitive.Description.displayName;

export {
  Dialog,
  DialogPortal,
  DialogOverlay,
  DialogTrigger,
  DialogClose,
  DialogContent,
  DialogHeader,
  DialogFooter,
  DialogTitle,
  DialogDescription,
};
